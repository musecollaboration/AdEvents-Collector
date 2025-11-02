"""
Настройки приложения с типизацией и валидацией.
Поддержка переменных окружения и значений по умолчанию.
"""

from pydantic_settings import BaseSettings
from functools import lru_cache

from pydantic import BaseModel, Field, field_validator, ConfigDict


"""
Настройки приложения с типизацией и валидацией.
Поддержка переменных окружения и значений по умолчанию.
"""


class Settings(BaseSettings):
    """Конфигурация приложения."""

    model_config = ConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore"
    )

    # Основные настройки
    environment: str = Field(default="development", description="Окружение")
    debug: bool = Field(default=False, description="Режим отладки")
    log_level: str = Field(default="INFO", description="Уровень логирования")

    # API настройки
    api_host: str = Field(default="0.0.0.0", description="Хост API")
    api_port: int = Field(default=8000, description="Порт API")
    api_workers: int = Field(default=1, description="Количество Uvicorn workers")

    # База данных
    database_url: str = Field(
        default="postgresql://postgres:postgres@localhost:5432/ad_events",
        description="URL подключения к PostgreSQL"
    )
    database_pool_size: int = Field(default=20, description="Размер пула соединений")
    database_max_overflow: int = Field(default=30, description="Максимальное превышение пула")

    # Redis
    redis_url: str = Field(
        default="redis://localhost:6379/0",
        description="URL подключения к Redis"
    )
    redis_max_connections: int = Field(default=50, description="Максимум соединений с Redis")

    # Очередь и батчинг
    batch_size: int = Field(default=1000, description="Размер батча для обработки")
    max_batch_size: int = Field(default=5000, description="Максимальный размер батча")
    queue_name: str = Field(default="events_queue", description="Имя очереди Redis")
    worker_timeout: int = Field(default=300, description="Таймаут worker в секундах")

    # Rate limiting
    rate_limit_per_minute: int = Field(default=100, description="Лимит запросов в минуту")
    rate_limit_burst: int = Field(default=200, description="Burst лимит")

    # Безопасность
    secret_key: str = Field(
        default="change-me-in-production-must-be-at-least-32-chars",
        description="Секретный ключ приложения"
    )
    allowed_hosts: list = Field(default=["*"], description="Разрешенные хосты")
    cors_origins: list = Field(default=["*"], description="CORS origins")

    # Мониторинг
    metrics_enabled: bool = Field(default=True, description="Включить метрики Prometheus")
    health_check_timeout: int = Field(default=30, description="Таймаут health check")

    # Партиционирование
    partition_retention_days: int = Field(default=30, description="Время хранения партиций в днях")
    auto_create_partitions: bool = Field(default=True, description="Автоматическое создание партиций")

    # Производительность
    max_connections_per_worker: int = Field(default=100, description="Максимум соединений на worker")
    connection_timeout: int = Field(default=60, description="Таймаут соединения")

    @field_validator('environment')
    @classmethod
    def validate_environment(cls, v: str) -> str:
        """Валидация окружения."""
        allowed_envs = ['development', 'testing', 'staging', 'production']
        if v not in allowed_envs:
            raise ValueError(f"Environment must be one of: {allowed_envs}")
        return v

    @field_validator('log_level')
    @classmethod
    def validate_log_level(cls, v: str) -> str:
        """Валидация уровня логирования."""
        allowed_levels = ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']
        v = v.upper()
        if v not in allowed_levels:
            raise ValueError(f"Log level must be one of: {allowed_levels}")
        return v

    @field_validator('database_url')
    @classmethod
    def validate_database_url(cls, v: str) -> str:
        """Валидация URL базы данных."""
        if not v.startswith('postgresql://'):
            raise ValueError("Database URL must start with 'postgresql://'")
        return v

    @field_validator('redis_url')
    @classmethod
    def validate_redis_url(cls, v: str) -> str:
        """Валидация URL Redis."""
        if not v.startswith('redis://'):
            raise ValueError("Redis URL must start with 'redis://'")
        return v

    @field_validator('batch_size')
    @classmethod
    def validate_batch_size(cls, v: int) -> int:
        """Валидация размера батча."""
        if v < 1 or v > 10000:
            raise ValueError("Batch size must be between 1 and 10000")
        return v

    @field_validator('api_port')
    @classmethod
    def validate_api_port(cls, v: int) -> int:
        """Валидация порта API."""
        if v < 1024 or v > 65535:
            raise ValueError("API port must be between 1024 and 65535")
        return v

    @field_validator('secret_key')
    @classmethod
    def validate_secret_key(cls, v: str) -> str:
        """Валидация секретного ключа."""
        if len(v) < 32:
            raise ValueError("Secret key must be at least 32 characters long")
        return v

    @property
    def is_production(self) -> bool:
        """Проверка production окружения."""
        return self.environment == "production"

    @property
    def is_development(self) -> bool:
        """Проверка development окружения."""
        return self.environment == "development"

    @property
    def is_testing(self) -> bool:
        """Проверка testing окружения."""
        return self.environment == "testing"

    def get_database_config(self) -> dict:
        """Получение конфигурации базы данных."""
        return {
            "url": self.database_url,
            "pool_size": self.database_pool_size,
            "max_overflow": self.database_max_overflow,
            "pool_timeout": self.connection_timeout,
            "pool_recycle": 3600,  # 1 час
        }

    def get_redis_config(self) -> dict:
        """Получение конфигурации Redis."""
        return {
            "url": self.redis_url,
            "max_connections": self.redis_max_connections,
            "socket_timeout": self.connection_timeout,
            "socket_connect_timeout": 10,
            "retry_on_timeout": True,
            "decode_responses": True,
        }

    def get_uvicorn_config(self) -> dict:
        """Получение конфигурации Uvicorn."""
        return {
            "host": self.api_host,
            "port": self.api_port,
            "workers": self.api_workers if self.is_production else 1,
            "reload": self.is_development,
            "access_log": not self.is_production,
            "log_level": self.log_level.lower(),
        }


@lru_cache()
def get_settings() -> Settings:
    """
    Получение настроек с кэшированием.

    Использует @lru_cache для кэширования экземпляра настроек,
    что предотвращает повторное чтение переменных окружения.
    """
    return Settings()


def get_test_settings() -> Settings:
    """Получение настроек для тестирования."""
    return Settings(
        environment="testing",
        database_url="postgresql://postgres:postgres@localhost:5432/ad_events_test",
        redis_url="redis://localhost:6379/1",
        batch_size=10,
        log_level="DEBUG"
    )
