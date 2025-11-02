-- Создание основной таблицы ad_events с партиционированием
CREATE TABLE IF NOT EXISTS ad_events (
    id BIGSERIAL,
    event_date DATE NOT NULL,
    event_hour INTEGER NOT NULL CHECK (event_hour >= 0 AND event_hour <= 23),
    event_id UUID NOT NULL,
    event_type VARCHAR(20) NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL,
    user_id VARCHAR(255) NOT NULL,
    session_id VARCHAR(255),
    ad_id VARCHAR(255) NOT NULL,
    campaign_id VARCHAR(255) NOT NULL,
    creative_id VARCHAR(255),
    publisher_id VARCHAR(255) NOT NULL,
    site_id VARCHAR(255),
    placement_id VARCHAR(255),
    device_type VARCHAR(20) NOT NULL,
    user_agent VARCHAR(1000),
    ip_address INET,
    country CHAR(2),
    bid_price DECIMAL(10,4),
    revenue DECIMAL(10,4),
    referrer VARCHAR(2000),
    page_url VARCHAR(2000),
    additional_data JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (id, event_date)
) PARTITION BY RANGE (event_date);

-- Создаем уникальный индекс по event_id и event_date для дедупликации (для партиционирования)
CREATE UNIQUE INDEX IF NOT EXISTS idx_ad_events_event_id ON ad_events (event_id, event_date);

-- Создаем индексы для производительности
CREATE INDEX IF NOT EXISTS idx_ad_events_timestamp ON ad_events (timestamp);
CREATE INDEX IF NOT EXISTS idx_ad_events_user_ad ON ad_events (user_id, ad_id);
CREATE INDEX IF NOT EXISTS idx_ad_events_campaign ON ad_events (campaign_id, event_type);
CREATE INDEX IF NOT EXISTS idx_ad_events_publisher ON ad_events (publisher_id, event_date);

-- Создаем партиции на сегодня и завтра
DO $$ 
DECLARE
    today DATE := CURRENT_DATE;
    tomorrow DATE := CURRENT_DATE + INTERVAL '1 day';
    today_str TEXT := to_char(today, 'YYYYMMDD');
    tomorrow_str TEXT := to_char(tomorrow, 'YYYYMMDD');
BEGIN
    -- Партиция на сегодня
    EXECUTE format('CREATE TABLE IF NOT EXISTS ad_events_%s PARTITION OF ad_events FOR VALUES FROM (%L) TO (%L)', 
                   today_str, today, tomorrow);
    
    -- Партиция на завтра
    EXECUTE format('CREATE TABLE IF NOT EXISTS ad_events_%s PARTITION OF ad_events FOR VALUES FROM (%L) TO (%L)', 
                   tomorrow_str, tomorrow, tomorrow + INTERVAL '1 day');
END $$;

-- Создание функции для автоматического создания партиций
CREATE OR REPLACE FUNCTION create_partition_if_not_exists(partition_date DATE)
RETURNS VOID AS $$
DECLARE
    partition_name TEXT;
    start_date DATE;
    end_date DATE;
BEGIN
    partition_name := 'ad_events_' || to_char(partition_date, 'YYYYMMDD');
    start_date := partition_date;
    end_date := partition_date + INTERVAL '1 day';
    
    -- Проверяем существование партиции
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.tables 
        WHERE table_name = partition_name
    ) THEN
        EXECUTE format('CREATE TABLE %I PARTITION OF ad_events FOR VALUES FROM (%L) TO (%L)', 
                       partition_name, start_date, end_date);
        
        -- Создаем индексы для новой партиции
        EXECUTE format('CREATE INDEX CONCURRENTLY idx_%s_timestamp ON %I (timestamp)', 
                       partition_name, partition_name);
        EXECUTE format('CREATE INDEX CONCURRENTLY idx_%s_user_ad ON %I (user_id, ad_id)', 
                       partition_name, partition_name);
        EXECUTE format('CREATE INDEX CONCURRENTLY idx_%s_campaign ON %I (campaign_id, event_type)', 
                       partition_name, partition_name);
    END IF;
END;
$$ LANGUAGE plpgsql;

-- Создаем расширения
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Создаем пользователя для приложения (если нужно)
-- CREATE USER adv_app WITH PASSWORD 'your_password';
-- GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO adv_app;
-- GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO adv_app;