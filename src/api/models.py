"""
Pydantic v2 модели для рекламных событий.
Валидация, сериализация и типизация данных.
"""

from datetime import datetime
from enum import Enum
from typing import Annotated, Dict, List, Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_validator, ConfigDict


class EventType(str, Enum):
    """Типы рекламных событий."""
    IMPRESSION = "impression"
    CLICK = "click"
    CONVERSION = "conversion"


class DeviceType(str, Enum):
    """Типы устройств."""
    DESKTOP = "desktop"
    MOBILE = "mobile"
    TABLET = "tablet"
    TV = "tv"
    UNKNOWN = "unknown"


# Типы с ограничениями для Pydantic v2
UserIdStr = Annotated[str, Field(min_length=1, max_length=255)]
AdIdStr = Annotated[str, Field(min_length=1, max_length=255)]
CampaignIdStr = Annotated[str, Field(min_length=1, max_length=255)]
PublisherIdStr = Annotated[str, Field(min_length=1, max_length=255)]
OptionalStr255 = Annotated[Optional[str], Field(None, max_length=255)]
OptionalStr1000 = Annotated[Optional[str], Field(None, max_length=1000)]
OptionalStr2000 = Annotated[Optional[str], Field(None, max_length=2000)]
OptionalStr45 = Annotated[Optional[str], Field(None, max_length=45)]
OptionalStr2 = Annotated[Optional[str], Field(None, max_length=2)]
MoneyFloat = Annotated[Optional[float], Field(None, ge=0.0, le=1000000.0)]
PositiveInt = Annotated[int, Field(gt=0)]


class AdEvent(BaseModel):
    """
    Модель рекламного события.

    Валидирует все входящие данные и обеспечивает типобезопасность.
    """

    model_config = ConfigDict(
        str_strip_whitespace=True,
        validate_assignment=True,
        use_enum_values=True,
        json_encoders={
            datetime: lambda v: v.isoformat(),
            UUID: str,
        }
    )

    # Основные поля
    event_id: UUID = Field(default_factory=uuid4, description="Уникальный ID события")
    event_type: EventType = Field(..., description="Тип события")
    timestamp: datetime = Field(default_factory=datetime.utcnow, description="Время события UTC")

    # Пользователь и сессия
    user_id: UserIdStr = Field(..., description="ID пользователя")
    session_id: OptionalStr255 = Field(None, description="ID сессии")

    # Реклама
    ad_id: AdIdStr = Field(..., description="ID рекламного объявления")
    campaign_id: CampaignIdStr = Field(..., description="ID рекламной кампании")
    creative_id: OptionalStr255 = Field(None, description="ID креатива")

    # Размещение
    publisher_id: PublisherIdStr = Field(..., description="ID паблишера")
    site_id: OptionalStr255 = Field(None, description="ID сайта")
    placement_id: OptionalStr255 = Field(None, description="ID размещения")

    # Устройство и контекст
    device_type: DeviceType = Field(default=DeviceType.UNKNOWN, description="Тип устройства")
    user_agent: OptionalStr1000 = Field(None, description="User-Agent браузера")
    ip_address: OptionalStr45 = Field(None, description="IP адрес пользователя")
    country: OptionalStr2 = Field(None, description="Код страны (ISO 3166-1 alpha-2)")

    # Финансовые данные
    bid_price: MoneyFloat = Field(None, description="Цена ставки")
    revenue: MoneyFloat = Field(None, description="Доход от события")

    # Дополнительные метаданные
    referrer: OptionalStr2000 = Field(None, description="Referrer URL")
    page_url: OptionalStr2000 = Field(None, description="URL страницы")
    additional_data: Optional[Dict[str, str]] = Field(
        default_factory=dict,
        description="Дополнительные данные в формате ключ-значение"
    )

    @field_validator('timestamp')
    @classmethod
    def validate_timestamp(cls, v: datetime) -> datetime:
        """Валидация временной метки."""
        from datetime import timezone

        # Приведём к UTC если есть timezone, иначе считаем что уже UTC
        if v.tzinfo is not None:
            utc_timestamp = v.astimezone(timezone.utc).replace(tzinfo=None)
        else:
            utc_timestamp = v

        now = datetime.now(timezone.utc).replace(tzinfo=None)

        # Проверяем, что событие не из будущего (с учетом часового пояса)
        if utc_timestamp > now:
            # Допускаем небольшое отклонение в 5 минут
            if (utc_timestamp - now).total_seconds() > 300:
                raise ValueError("Event timestamp cannot be in the future")

        # Проверяем, что событие не слишком старое (максимум 7 дней)
        if (now - utc_timestamp).days > 7:
            raise ValueError("Event timestamp is too old (max 7 days)")

        return utc_timestamp

    @field_validator('additional_data')
    @classmethod
    def validate_additional_data(cls, v: Optional[Dict[str, str]]) -> Dict[str, str]:
        """Валидация дополнительных данных."""
        if v is None:
            return {}

        # Ограничиваем количество дополнительных полей
        if len(v) > 20:
            raise ValueError("Too many additional data fields (max 20)")

        # Ограничиваем длину ключей и значений
        for key, value in v.items():
            if len(key) > 100:
                raise ValueError(f"Additional data key too long: {key[:50]}...")
            if len(value) > 1000:
                raise ValueError(f"Additional data value too long for key: {key}")

        return v

    @field_validator('ip_address')
    @classmethod
    def validate_ip_address(cls, v: Optional[str]) -> Optional[str]:
        """Валидация IP адреса."""
        if v is None:
            return v

        import ipaddress
        try:
            ipaddress.ip_address(v)
            return v
        except ValueError as exc:
            raise ValueError(f"Invalid IP address: {v}") from exc

    @field_validator('country')
    @classmethod
    def validate_country(cls, v: Optional[str]) -> Optional[str]:
        """Валидация кода страны."""
        if v is None:
            return v

        if len(v) != 2 or not v.isalpha():
            raise ValueError("Country code must be 2 letters (ISO 3166-1 alpha-2)")

        return v.upper()


class AdEventBatch(BaseModel):
    """
    Модель для батчевой обработки событий.
    """

    events: List[AdEvent] = Field(..., min_length=1, max_length=1000, description="Список событий")
    batch_id: UUID = Field(default_factory=uuid4, description="ID батча")
    received_at: datetime = Field(default_factory=datetime.utcnow, description="Время получения батча")

    @field_validator('events')
    @classmethod
    def validate_events_unique(cls, v: List[AdEvent]) -> List[AdEvent]:
        """Проверяем уникальность событий в батче."""
        seen_events = set()

        for event in v:
            # Создаем ключ уникальности
            event_key = (
                event.user_id,
                event.ad_id,
                event.event_type,
                int(event.timestamp.timestamp())
            )

            if event_key in seen_events:
                raise ValueError(f"Duplicate event in batch: {event_key}")

            seen_events.add(event_key)

        return v


class EventResponse(BaseModel):
    """Модель ответа на обработку события."""

    status: Annotated[str, Field(pattern=r"^(accepted|duplicate|error)$")] = Field(..., description="Статус обработки")
    message: str = Field(..., description="Сообщение")
    event_id: Optional[UUID] = Field(None, description="ID события")
    processed_at: datetime = Field(default_factory=datetime.utcnow, description="Время обработки")


class BatchResponse(BaseModel):
    """Модель ответа на обработку батча."""

    status: str = Field(..., description="Статус обработки батча")
    accepted: PositiveInt = Field(..., description="Количество принятых событий")
    duplicates: int = Field(default=0, description="Количество дубликатов")
    errors: int = Field(default=0, description="Количество ошибок")
    total: PositiveInt = Field(..., description="Общее количество событий")
    batch_id: UUID = Field(..., description="ID батча")
    processed_at: datetime = Field(default_factory=datetime.utcnow, description="Время обработки")


class HealthCheck(BaseModel):
    """Модель для health check ответа."""

    status: Annotated[str, Field(pattern=r"^(healthy|unhealthy)$")] = Field(..., description="Общий статус здоровья")
    timestamp: int = Field(..., description="Unix timestamp проверки")
    services: Dict[str, str] = Field(..., description="Статус отдельных сервисов")
    version: str = Field(default="1.0.0", description="Версия сервиса")
    uptime: Optional[int] = Field(None, description="Время работы в секундах")


class QueueStats(BaseModel):
    """Модель статистики очереди."""

    queue_length: int = Field(..., ge=0, description="Длина очереди")
    processed_total: int = Field(default=0, ge=0, description="Всего обработано")
    errors_total: int = Field(default=0, ge=0, description="Всего ошибок")
    avg_processing_time: Optional[float] = Field(None, ge=0.0, description="Среднее время обработки")
    timestamp: int = Field(..., description="Unix timestamp статистики")


class DatabaseEvent(BaseModel):
    """
    Модель для хранения события в базе данных.
    Оптимизирована для партиционирования и индексации.
    """

    # Партиционирование по дате
    event_date: datetime = Field(..., description="Дата события для партиционирования")
    event_hour: int = Field(..., ge=0, le=23, description="Час события для субпартиционирования")

    # Основные поля (повторяем из AdEvent для ясности)
    event_id: UUID = Field(..., description="Уникальный ID события")
    event_type: EventType = Field(..., description="Тип события")
    timestamp: datetime = Field(..., description="Время события UTC")

    user_id: str = Field(..., max_length=255, description="ID пользователя")
    session_id: Optional[str] = Field(None, max_length=255, description="ID сессии")

    ad_id: str = Field(..., max_length=255, description="ID рекламного объявления")
    campaign_id: str = Field(..., max_length=255, description="ID рекламной кампании")
    creative_id: Optional[str] = Field(None, max_length=255, description="ID креатива")

    publisher_id: str = Field(..., max_length=255, description="ID паблишера")
    site_id: Optional[str] = Field(None, max_length=255, description="ID сайта")
    placement_id: Optional[str] = Field(None, max_length=255, description="ID размещения")

    device_type: DeviceType = Field(..., description="Тип устройства")
    user_agent: Optional[str] = Field(None, max_length=1000, description="User-Agent")
    ip_address: Optional[str] = Field(None, max_length=45, description="IP адрес")
    country: Optional[str] = Field(None, max_length=2, description="Код страны")

    bid_price: Optional[float] = Field(None, description="Цена ставки")
    revenue: Optional[float] = Field(None, description="Доход от события")

    referrer: Optional[str] = Field(None, max_length=2000, description="Referrer URL")
    page_url: Optional[str] = Field(None, max_length=2000, description="URL страницы")
    additional_data: Optional[Dict[str, str]] = Field(None, description="Дополнительные данные")

    # Служебные поля
    created_at: datetime = Field(default_factory=datetime.utcnow, description="Время создания записи")

    @classmethod
    def from_ad_event(cls, event: AdEvent) -> "DatabaseEvent":
        """Создание DatabaseEvent из AdEvent."""
        return cls(
            event_date=event.timestamp.date(),
            event_hour=event.timestamp.hour,
            event_id=event.event_id,
            event_type=event.event_type,
            timestamp=event.timestamp,
            user_id=event.user_id,
            session_id=event.session_id,
            ad_id=event.ad_id,
            campaign_id=event.campaign_id,
            creative_id=event.creative_id,
            publisher_id=event.publisher_id,
            site_id=event.site_id,
            placement_id=event.placement_id,
            device_type=event.device_type,
            user_agent=event.user_agent,
            ip_address=event.ip_address,
            country=event.country,
            bid_price=event.bid_price,
            revenue=event.revenue,
            referrer=event.referrer,
            page_url=event.page_url,
            additional_data=event.additional_data,
        )
