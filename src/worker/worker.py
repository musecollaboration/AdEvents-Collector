"""
RQ Worker для обработки задач в фоне.
"""

import redis
import structlog
from rq import Worker, Queue

from src.core.settings import get_settings

# Настройка логирования
logger = structlog.get_logger(__name__)


def main():
    """Запуск RQ Worker."""
    settings = get_settings()

    # Подключение к Redis
    redis_conn = redis.from_url(settings.redis_url)

    # Создание очереди
    queue = Queue(connection=redis_conn)

    logger.info("Starting RQ Worker", redis_url=settings.redis_url)

    # Запуск worker
    worker = Worker([queue], connection=redis_conn)
    worker.work()


if __name__ == "__main__":
    main()
