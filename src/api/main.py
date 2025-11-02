"""
FastAPI приложение для сбора рекламных событий.
Production-ready сервис с rate limiting, метриками и обработкой ошибок.
"""

import asyncio
import time
from contextlib import asynccontextmanager
from typing import Dict, List, Optional, Union

import redis.asyncio as aioredis
import structlog
from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from prometheus_client import Counter, Histogram, make_asgi_app
from rq import Queue
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from src.api.models import AdEvent, AdEventBatch, EventType, HealthCheck
from src.core.settings import get_settings

# Настройка логирования
structlog.configure(
    processors=[
        structlog.stdlib.filter_by_level,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
        structlog.processors.JSONRenderer(),
    ],
    context_class=dict,
    logger_factory=structlog.stdlib.LoggerFactory(),
    wrapper_class=structlog.stdlib.BoundLogger,
    cache_logger_on_first_use=True,
)

logger = structlog.get_logger(__name__)

# Prometheus метрики
events_received_counter = Counter(
    "ad_events_received_total",
    "Total number of ad events received",
    ["event_type", "status"]
)

request_duration_histogram = Histogram(
    "request_duration_seconds",
    "Request duration in seconds",
    ["method", "endpoint", "status_code"]
)

# Rate limiting
limiter = Limiter(key_func=get_remote_address)

# Глобальные переменные для зависимостей
redis_client: Optional[aioredis.Redis] = None
rq_queue: Optional[Queue] = None
settings = get_settings()

# Логируем настройки для отладки
logger.info("Application settings", environment=settings.environment)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Управление жизненным циклом приложения."""
    global redis_client, rq_queue

    # Инициализация Redis
    redis_client = aioredis.from_url(
        settings.redis_url,
        encoding="utf-8",
        decode_responses=True,
        max_connections=20,
        retry_on_timeout=True,
    )

    # Инициализация RQ очереди (sync Redis для RQ)
    import redis
    sync_redis = redis.from_url(settings.redis_url)
    rq_queue = Queue(connection=sync_redis, default_timeout=300)

    logger.info("Application started", redis_url=settings.redis_url)

    yield

    # Закрытие соединений
    if redis_client:
        await redis_client.close()

    logger.info("Application shutdown")


# Создание FastAPI приложения
app = FastAPI(
    title="Ad Events Collector",
    description="Production-ready сервис сбора рекламных событий",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",  # Временно включаем для тестирования
    redoc_url="/redoc",  # Временно включаем для тестирования
)

# Middleware
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if settings.environment != "production" else [],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

# Rate limiting
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Добавление Prometheus метрик
metrics_app = make_asgi_app()
app.mount("/metrics", metrics_app)


async def get_redis() -> aioredis.Redis:
    """Dependency для получения Redis клиента."""
    if redis_client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis connection not available"
        )
    return redis_client


async def get_queue() -> Queue:
    """Dependency для получения RQ очереди."""
    if rq_queue is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Queue not available"
        )
    return rq_queue


@app.middleware("http")
async def metrics_middleware(request: Request, call_next):
    """Middleware для сбора метрик производительности."""
    start_time = time.time()

    response = await call_next(request)

    # Записываем метрики
    duration = time.time() - start_time
    request_duration_histogram.labels(
        method=request.method,
        endpoint=request.url.path,
        status_code=response.status_code
    ).observe(duration)

    return response


@app.get("/health", response_model=HealthCheck)
async def health_check(redis: aioredis.Redis = Depends(get_redis)) -> HealthCheck:
    """Проверка здоровья сервиса."""
    try:
        # Проверяем Redis
        await redis.ping()
        redis_status = "healthy"
    except Exception as e:
        logger.error("Redis health check failed", error=str(e))
        redis_status = "unhealthy"

    # Общий статус
    is_healthy = redis_status == "healthy"

    return HealthCheck(
        status="healthy" if is_healthy else "unhealthy",
        timestamp=int(time.time()),
        services={
            "redis": redis_status,
            "api": "healthy"
        }
    )


@app.get("/ready")
async def readiness_check(redis: aioredis.Redis = Depends(get_redis)) -> Dict[str, str]:
    """Проверка готовности к обработке запросов."""
    try:
        await redis.ping()
        return {"status": "ready"}
    except Exception as e:
        logger.error("Readiness check failed", error=str(e))
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service not ready"
        )


async def deduplicate_event(redis: aioredis.Redis, event: AdEvent) -> bool:
    """
    Дедупликация события на основе комбинации полей.
    Возвращает True, если событие новое (не дубликат).
    """
    # Создаем уникальный ключ на основе важных полей
    dedup_key = f"event:{event.user_id}:{event.ad_id}:{event.event_type}:{event.timestamp}"

    # Проверяем существование ключа и устанавливаем TTL
    is_new = await redis.set(dedup_key, "1", ex=3600, nx=True)  # TTL 1 час

    return bool(is_new)


@app.post("/events", status_code=status.HTTP_202_ACCEPTED)
@limiter.limit("100/minute")
async def collect_event(
    request: Request,
    event: AdEvent,
    redis: aioredis.Redis = Depends(get_redis),
    queue: Queue = Depends(get_queue)
) -> Dict[str, str]:
    """
    Сбор одного рекламного события.

    Rate limit: 100 запросов в минуту на IP.
    """
    try:
        # Дедупликация
        is_new_event = await deduplicate_event(redis, event)

        if not is_new_event:
            logger.info("Duplicate event detected", event_id=event.model_dump())
            events_received_counter.labels(
                event_type=event.event_type,
                status="duplicate"
            ).inc()
            return {"status": "duplicate", "message": "Event already processed"}

        # Добавляем событие в очередь Redis для батчинга
        await redis.lpush("events_queue", event.model_dump_json())

        # Если накопилось достаточно событий, запускаем задачу обработки
        queue_length = await redis.llen("events_queue")
        if queue_length >= settings.batch_size:
            # Запускаем задачу обработки батча
            queue.enqueue("src.worker.tasks.process_events_batch")

        # Метрики
        events_received_counter.labels(
            event_type=event.event_type,
            status="accepted"
        ).inc()

        logger.info("Event accepted", event_type=event.event_type, user_id=event.user_id)

        return {"status": "accepted", "message": "Event queued for processing"}

    except Exception as e:
        logger.error("Error processing event", error=str(e), event=event.model_dump())
        events_received_counter.labels(
            event_type=event.event_type,
            status="error"
        ).inc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal server error"
        )


@app.post("/events/batch", status_code=status.HTTP_202_ACCEPTED)
@limiter.limit("10/minute")
async def collect_events_batch(
    request: Request,
    batch: AdEventBatch,
    redis: aioredis.Redis = Depends(get_redis),
    queue: Queue = Depends(get_queue)
) -> Dict[str, Union[str, int]]:
    """
    Сбор батча рекламных событий.

    Rate limit: 10 батчей в минуту на IP.
    """
    if len(batch.events) > settings.max_batch_size:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Batch size too large. Maximum: {settings.max_batch_size}"
        )

    try:
        accepted_count = 0
        duplicate_count = 0

        # Обрабатываем каждое событие в батче
        for event in batch.events:
            is_new_event = await deduplicate_event(redis, event)

            if is_new_event:
                await redis.lpush("events_queue", event.model_dump_json())
                accepted_count += 1
                events_received_counter.labels(
                    event_type=event.event_type,
                    status="accepted"
                ).inc()
            else:
                duplicate_count += 1
                events_received_counter.labels(
                    event_type=event.event_type,
                    status="duplicate"
                ).inc()

        # Проверяем, нужно ли запустить обработку
        queue_length = await redis.llen("events_queue")
        if queue_length >= settings.batch_size:
            queue.enqueue("src.worker.tasks.process_events_batch")

        logger.info(
            "Batch processed",
            total=len(batch.events),
            accepted=accepted_count,
            duplicates=duplicate_count
        )

        return {
            "status": "processed",
            "accepted": accepted_count,
            "duplicates": duplicate_count,
            "total": len(batch.events)
        }

    except Exception as e:
        logger.error("Error processing batch", error=str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal server error"
        )


@app.get("/stats")
async def get_stats(redis: aioredis.Redis = Depends(get_redis)) -> Dict[str, int]:
    """Получение статистики очереди."""
    try:
        queue_length = await redis.llen("events_queue")
        return {
            "queue_length": queue_length,
            "timestamp": int(time.time())
        }
    except Exception as e:
        logger.error("Error getting stats", error=str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal server error"
        )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "src.api.main:app",
        host="0.0.0.0",
        port=8000,
        reload=settings.environment == "development",
        log_config=None,  # Используем structlog
        access_log=False,
    )
