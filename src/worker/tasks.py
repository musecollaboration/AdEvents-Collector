"""
RQ Worker задачи для батчевой обработки рекламных событий.
Высокопроизводительная вставка в PostgreSQL через COPY.
"""

import json
import time
from datetime import datetime
from io import StringIO
from typing import Dict, List, Optional, Tuple

import psycopg2
import redis
import structlog
from psycopg2.extras import execute_values
from rq import get_current_job

from src.api.models import AdEvent, DatabaseEvent
from src.core.settings import get_settings

# Настройка логирования
logger = structlog.get_logger(__name__)
settings = get_settings()


def get_redis_connection() -> redis.Redis:
    """Получение Redis соединения."""
    return redis.from_url(settings.redis_url, decode_responses=True)


def get_postgres_connection() -> psycopg2.extensions.connection:
    """Получение PostgreSQL соединения."""
    conn = psycopg2.connect(settings.database_url)
    conn.autocommit = True
    return conn


def create_partitions_if_needed(conn: psycopg2.extensions.connection, events: List[DatabaseEvent]) -> None:
    """
    Создание партиций PostgreSQL по дате, если они не существуют.
    """
    cursor = conn.cursor()

    # Получаем уникальные даты из событий
    unique_dates = set(event.event_date.strftime('%Y%m%d') for event in events)

    for date_str in unique_dates:
        table_name = f"ad_events_{date_str}"

        # Проверяем существование партиции
        cursor.execute("""
            SELECT EXISTS (
                SELECT 1 FROM information_schema.tables 
                WHERE table_name = %s
            )
        """, (table_name,))

        if not cursor.fetchone()[0]:
            # Создаем партицию
            date_obj = datetime.strptime(date_str, '%Y%m%d').date()
            next_date = date_obj.replace(day=date_obj.day + 1) if date_obj.day < 28 else date_obj.replace(month=date_obj.month + 1, day=1)

            cursor.execute(f"""
                CREATE TABLE {table_name} PARTITION OF ad_events 
                FOR VALUES FROM ('{date_obj}') TO ('{next_date}')
            """)

            # Создаем индексы для партиции
            cursor.execute(f"""
                CREATE INDEX CONCURRENTLY idx_{table_name}_timestamp 
                ON {table_name} (timestamp)
            """)
            cursor.execute(f"""
                CREATE INDEX CONCURRENTLY idx_{table_name}_user_ad 
                ON {table_name} (user_id, ad_id)
            """)
            cursor.execute(f"""
                CREATE INDEX CONCURRENTLY idx_{table_name}_campaign 
                ON {table_name} (campaign_id, event_type)
            """)

            logger.info("Created partition", table_name=table_name, date=date_str)

    cursor.close()


def bulk_insert_events_copy(conn: psycopg2.extensions.connection, events: List[DatabaseEvent]) -> int:
    """
    Высокопроизводительная вставка событий через PostgreSQL COPY.

    Returns:
        int: Количество вставленных записей
    """
    if not events:
        return 0

    cursor = conn.cursor()

    # Подготавливаем данные для COPY
    buffer = StringIO()

    for event in events:
        # Конвертируем в строку для COPY
        row_data = [
            event.event_date.isoformat(),
            str(event.event_hour),
            str(event.event_id),
            event.event_type.value,
            event.timestamp.isoformat(),
            event.user_id,
            event.session_id or '\\N',
            event.ad_id,
            event.campaign_id,
            event.creative_id or '\\N',
            event.publisher_id,
            event.site_id or '\\N',
            event.placement_id or '\\N',
            event.device_type.value,
            event.user_agent or '\\N',
            event.ip_address or '\\N',
            event.country or '\\N',
            str(event.bid_price) if event.bid_price is not None else '\\N',
            str(event.revenue) if event.revenue is not None else '\\N',
            event.referrer or '\\N',
            event.page_url or '\\N',
            json.dumps(event.additional_data) if event.additional_data else '\\N',
            event.created_at.isoformat()
        ]

        # Экранируем табы и переносы строк
        escaped_row = []
        for field in row_data:
            if field != '\\N':
                field = field.replace('\\', '\\\\').replace('\t', '\\t').replace('\n', '\\n').replace('\r', '\\r')
            escaped_row.append(field)

        buffer.write('\t'.join(escaped_row) + '\n')

    buffer.seek(0)

    # Выполняем COPY
    try:
        cursor.copy_from(
            buffer,
            'ad_events',
            columns=(
                'event_date', 'event_hour', 'event_id', 'event_type', 'timestamp',
                'user_id', 'session_id', 'ad_id', 'campaign_id', 'creative_id',
                'publisher_id', 'site_id', 'placement_id', 'device_type',
                'user_agent', 'ip_address', 'country', 'bid_price', 'revenue',
                'referrer', 'page_url', 'additional_data', 'created_at'
            ),
            null='\\N'
        )

        inserted_count = len(events)
        logger.info("COPY operation completed", inserted_count=inserted_count)

    except psycopg2.Error as e:
        logger.error("COPY operation failed", error=str(e))
        conn.rollback()

        # Fallback к INSERT ON CONFLICT
        inserted_count = bulk_insert_events_fallback(cursor, events)

    finally:
        cursor.close()
        buffer.close()

    return inserted_count


def bulk_insert_events_fallback(cursor: psycopg2.extensions.cursor, events: List[DatabaseEvent]) -> int:
    """
    Fallback метод вставки через INSERT ON CONFLICT.
    """
    logger.info("Using INSERT ON CONFLICT fallback", events_count=len(events))

    insert_query = """
        INSERT INTO ad_events (
            event_date, event_hour, event_id, event_type, timestamp,
            user_id, session_id, ad_id, campaign_id, creative_id,
            publisher_id, site_id, placement_id, device_type,
            user_agent, ip_address, country, bid_price, revenue,
            referrer, page_url, additional_data, created_at
        ) VALUES %s
        ON CONFLICT (event_id) DO NOTHING
    """

    # Подготавливаем данные для execute_values
    values_list = []
    for event in events:
        values_list.append((
            event.event_date,
            event.event_hour,
            event.event_id,
            event.event_type.value,
            event.timestamp,
            event.user_id,
            event.session_id,
            event.ad_id,
            event.campaign_id,
            event.creative_id,
            event.publisher_id,
            event.site_id,
            event.placement_id,
            event.device_type.value,
            event.user_agent,
            event.ip_address,
            event.country,
            event.bid_price,
            event.revenue,
            event.referrer,
            event.page_url,
            json.dumps(event.additional_data) if event.additional_data else None,
            event.created_at
        ))

    try:
        execute_values(
            cursor,
            insert_query,
            values_list,
            template=None,
            page_size=1000
        )
        return len(events)

    except psycopg2.Error as e:
        logger.error("INSERT ON CONFLICT failed", error=str(e))
        return 0


def process_events_batch(batch_size: Optional[int] = None) -> Dict[str, int]:
    """
    Основная задача обработки батча событий.

    Args:
        batch_size: Размер батча (по умолчанию из настроек)

    Returns:
        Dict с результатами обработки
    """
    if batch_size is None:
        batch_size = settings.batch_size

    job = get_current_job()
    start_time = time.time()

    redis_conn = get_redis_connection()

    logger.info("Starting batch processing", batch_size=batch_size, job_id=job.id if job else None)

    # Получаем события из Redis очереди
    raw_events = redis_conn.lrange("events_queue", 0, batch_size - 1)

    if not raw_events:
        logger.info("No events to process")
        return {"processed": 0, "errors": 0, "skipped": 0}

    # Удаляем обработанные события из очереди
    redis_conn.ltrim("events_queue", len(raw_events), -1)

    # Парсим события
    parsed_events: List[AdEvent] = []
    parse_errors = 0

    for raw_event in raw_events:
        try:
            event_data = json.loads(raw_event)
            event = AdEvent.model_validate(event_data)
            parsed_events.append(event)
        except Exception as e:
            logger.error("Failed to parse event", error=str(e), raw_event=raw_event[:200])
            parse_errors += 1

    if not parsed_events:
        logger.warning("No valid events to process", parse_errors=parse_errors)
        return {"processed": 0, "errors": parse_errors, "skipped": len(raw_events)}

    # Конвертируем в DatabaseEvent
    db_events = [DatabaseEvent.from_ad_event(event) for event in parsed_events]

    # Подключение к базе данных
    try:
        conn = get_postgres_connection()

        # Создаем партиции если нужно
        create_partitions_if_needed(conn, db_events)

        # Вставляем события
        inserted_count = bulk_insert_events_copy(conn, db_events)

        conn.close()

        processing_time = time.time() - start_time

        # Обновляем метрики в Redis
        redis_conn.hincrby("metrics:events", "total_processed", inserted_count)
        redis_conn.hincrby("metrics:events", "total_errors", parse_errors)
        redis_conn.hset("metrics:events", "last_batch_time", processing_time)
        redis_conn.hset("metrics:events", "last_processed_at", int(time.time()))

        logger.info(
            "Batch processing completed",
            inserted=inserted_count,
            parse_errors=parse_errors,
            processing_time=processing_time,
            events_per_second=inserted_count / processing_time if processing_time > 0 else 0
        )

        return {
            "processed": inserted_count,
            "errors": parse_errors,
            "skipped": len(raw_events) - len(parsed_events) - parse_errors,
            "processing_time": processing_time
        }

    except Exception as e:
        logger.error("Batch processing failed", error=str(e), batch_size=len(db_events))

        # Возвращаем события обратно в очередь при ошибке
        for raw_event in raw_events:
            redis_conn.lpush("events_queue", raw_event)

        return {"processed": 0, "errors": len(raw_events), "skipped": 0}


def cleanup_old_partitions() -> Dict[str, int]:
    """
    Задача очистки старых партиций (старше 30 дней).
    """
    logger.info("Starting partition cleanup")

    try:
        conn = get_postgres_connection()
        cursor = conn.cursor()

        # Находим партиции старше 30 дней
        cursor.execute("""
            SELECT schemaname, tablename 
            FROM pg_tables 
            WHERE tablename LIKE 'ad_events_%' 
            AND tablename ~ '^ad_events_[0-9]{8}$'
        """)

        partitions = cursor.fetchall()
        dropped_count = 0

        for schema, table_name in partitions:
            # Извлекаем дату из имени таблицы
            date_str = table_name.replace('ad_events_', '')
            try:
                partition_date = datetime.strptime(date_str, '%Y%m%d')
                days_old = (datetime.now() - partition_date).days

                if days_old > 30:
                    cursor.execute(f"DROP TABLE {schema}.{table_name}")
                    dropped_count += 1
                    logger.info("Dropped old partition", table=table_name, days_old=days_old)

            except ValueError:
                logger.warning("Invalid partition name format", table=table_name)

        cursor.close()
        conn.close()

        logger.info("Partition cleanup completed", dropped_count=dropped_count)
        return {"dropped_partitions": dropped_count}

    except Exception as e:
        logger.error("Partition cleanup failed", error=str(e))
        return {"dropped_partitions": 0, "error": str(e)}


def get_processing_stats() -> Dict[str, int]:
    """
    Получение статистики обработки событий.
    """
    redis_conn = get_redis_connection()

    stats = redis_conn.hgetall("metrics:events")

    return {
        "total_processed": int(stats.get("total_processed", 0)),
        "total_errors": int(stats.get("total_errors", 0)),
        "last_batch_time": float(stats.get("last_batch_time", 0.0)),
        "last_processed_at": int(stats.get("last_processed_at", 0)),
        "queue_length": redis_conn.llen("events_queue")
    }
