# Архитектура масштабирования: мониторинг позиций Ozon

> Часть 3 тестового задания. 500 товаров × 20 запросов = **10 000 проверок/день**.

## 1. Контекст и цели

| Параметр | Значение |
|----------|----------|
| Объём | 10 000 проверок/день (~7 req/min в среднем) |
| Хранение | PostgreSQL |
| Алерт | Telegram, если позиция < 50 |
| SLA | Сервис не должен блокироваться Ozon |

Ключевое ограничение — **antibot Ozon**: один IP выдерживает ~30–40 поисков/час. Для 10 000 проверок нужны распределённый сбор, очереди и прокси.

---

## 2. Стек технологий

| Компонент | Технология | Почему |
|-----------|------------|--------|
| Язык воркеров | **Python 3.11+** | Уже есть рабочий парсер на Playwright |
| Очередь задач | **Celery + Redis** | Простая горизонтальная масштабируемость, retry, rate limiting |
| БД | **PostgreSQL 15** | ACID, индексы по (sku, query, date), JSONB для сырых ответов |
| Планировщик | **Celery Beat** | Cron-расписание: равномерное распределение 10k задач за 24ч |
| Прокси | **Residential proxy pool** (Bright Data / IPRoyal / локальный провайдер) | Ozon блокирует datacenter IP; residential выглядят как обычные пользователи |
| Мониторинг | **Prometheus + Grafana** | Метрики: success rate, latency, block rate |
| Алерты | **Telegram Bot API** | Бизнес-требование |
| Инфра | **Docker Compose** (dev) → **Kubernetes** (prod) | Изоляция воркеров, autoscaling |
| Secrets | **HashiCorp Vault** или K8s Secrets | API keys прокси, Telegram token |

**Альтернатива очереди:** Apache Kafka + Faust — если нужна event-driven архитектура и replay истории. Для 10k/день Celery достаточно и проще в поддержке.

---

## 3. Архитектура

```mermaid
flowchart TB
    subgraph Scheduler
        Beat[Celery Beat]
    end

    subgraph Queue
        Redis[(Redis)]
    end

    subgraph Workers
        W1[Worker 1]
        W2[Worker 2]
        WN[Worker N]
    end

    subgraph External
        Ozon[Ozon composer API]
        Proxy[Residential Proxy Pool]
        TG[Telegram Bot]
    end

    subgraph Storage
        PG[(PostgreSQL)]
    end

    subgraph Monitoring
        Prom[Prometheus]
        Graf[Grafana]
    end

    Beat -->|enqueue 10k tasks/day| Redis
    Redis --> W1 & W2 & WN
    W1 & W2 & WN --> Proxy
    Proxy --> Ozon
    W1 & W2 & WN -->|position results| PG
    W1 & W2 & WN -->|position < 50| TG
    W1 & W2 & WN --> Prom
    Prom --> Graf
```

### Поток данных

1. **Celery Beat** каждые N минут создаёт задачи `(query, sku)` из таблицы `monitoring_pairs` (500 × 20 = 10 000).
2. **Worker** берёт задачу, получает прокси из пула, запускает Playwright-сессию (или HTTP к composer API с cookies).
3. Результат пишется в `position_checks`:
   ```sql
   CREATE TABLE position_checks (
       id BIGSERIAL PRIMARY KEY,
       query TEXT NOT NULL,
       sku TEXT NOT NULL,
       position INT,              -- NULL если not_found
       page INT,
       total_checked INT,
       checked_at TIMESTAMPTZ NOT NULL DEFAULT now(),
       proxy_ip INET,
       duration_ms INT,
       status TEXT NOT NULL       -- 'ok', 'not_found', 'blocked', 'error'
   );
   CREATE INDEX idx_checks_sku_query_date ON position_checks (sku, query, checked_at DESC);
   ```
4. **Alert Service** (Celery task или PostgreSQL trigger + NOTIFY):
   - `position IS NOT NULL AND position >= 50` → OK
   - `position < 50 OR position IS NULL (not_found)` → Telegram alert с деталями

### Расписание 10 000 задач/день

- 10 000 / 24ч ≈ **417 задач/час** ≈ **7 задач/мин**
- При ~15 сек на задачу (включая паузы) нужно **~2 параллельных воркера**
- С запасом на retry и блокировки: **5–8 воркеров**

Распределение: случайный jitter ±30% между задачами одной пары, чтобы не создавать «волны» запросов.

---

## 4. Устойчивость к блокировкам

### 4.1. Прокси

| Параметр | Значение |
|----------|----------|
| Тип | Residential (RU geo) |
| Размер пула | 50–100 IP |
| Ротация | Новый IP каждые 5–10 запросов или при HTTP 403 |
| Sticky session | 1 IP = 1 Playwright profile на время одного поиска (до 13 API calls) |

### 4.2. Rate limiting

```python
# Per-proxy limits (token bucket in Redis)
MAX_REQUESTS_PER_PROXY_HOUR = 30
MIN_DELAY_BETWEEN_REQUESTS_SEC = 2.0
MAX_CONCURRENT_PER_PROXY = 1
```

- **Глобальный лимит:** 150 req/min (с запасом от 7 req/min среднего)
- **Backoff:** exponential 2^n секунд при 403, max 5 минут
- **Circuit breaker:** если прокси получил 3 блокировки подряд → исключить на 1 час

### 4.3. Playwright vs API-only

| Режим | Когда |
|-------|-------|
| Playwright warm-up | Первый запрос с нового IP — получить cookies |
| composer API | Последующие страницы поиска — быстрее, меньше ресурсов |
| Fallback Playwright DOM | Если API вернул пустой widget |

### 4.4. Retry policy

```
max_retries = 3
retry_on = [403, 429, timeout, empty_widget]
retry_delay = random(5, 15) seconds
dead_letter_queue = Redis list "failed_checks"
```

Задачи из DLQ обрабатываются вручную или повторно ночью с другим прокси-пулом.

---

## 5. Алертинг в Telegram

```python
# Псевдокод
if result.position != "not_found" and result.position < 50:
    send_telegram(
        chat_id=ALERT_CHAT,
        text=f"⚠️ Позиция упала!\n"
             f"Запрос: {query}\n"
             f"SKU: {sku}\n"
             f"Позиция: {result.position} (было {previous_position})\n"
             f"Время: {result.timestamp}"
    )
```

**Дедупликация:** не слать повторный алерт, если позиция не изменилась за последние 6 часов.

**Эскалация:** 3 подряд `blocked` → алерт DevOps, не бизнесу.

---

## 6. Риски и митигация

| Риск | Вероятность | Влияние | Митигация |
|------|-------------|---------|-----------|
| Массовая блокировка IP | Высокая | Потеря данных | Residential pool, circuit breaker, DLQ |
| Изменение API Ozon | Средняя | Парсер ломается | Мониторинг success rate, fallback на DOM, алерт при падении >10% |
| Captcha на всех IP | Средняя | Полная остановка | Ручной cookie refresh, CAPTCHA-solving service (2Captcha ~$3/1000), снизить частоту |
| Дублирование алертов | Низкая | Шум | Дедупликация, агрегация за час |
| Рост до 100k/день | Низкая | Нехватка прокси | Kafka, больше воркеров, несколько прокси-провайдеров |

---

## 7. Примерный бюджет (месяц)

| Статья | Расчёт | USD/мес |
|--------|--------|---------|
| VPS / K8s (3 nodes, 2 vCPU, 4GB) | Hetzner / Yandex Cloud | $30–50 |
| PostgreSQL managed | 10GB, backups | $15–25 |
| Redis managed | 1GB | $10–15 |
| Residential proxy (50 IP, ~300GB) | IPRoyal / Bright Data | $50–80 |
| Telegram Bot | Free | $0 |
| Monitoring (Grafana Cloud free tier) | Free | $0 |
| CAPTCHA solving (резерв, ~500/мес) | 2Captcha | $5 |
| **Итого** | | **$110–175/мес** |

При масштабе 100k/день: прокси ~$300–500, воркеры ~$100–150 → **$500–700/мес**.

---

## 8. Этапы внедрения

1. **Неделя 1:** Dockerize парсер, Celery + Redis, PostgreSQL schema
2. **Неделя 2:** Proxy integration, rate limiting, метрики
3. **Неделя 3:** Telegram alerts, dashboard, DLQ
4. **Неделя 4:** Load test 10k/день, tuning, документация

---

## 9. KPI для мониторинга

| Метрика | Целевое значение |
|---------|------------------|
| Success rate | > 95% |
| Block rate | < 3% |
| p95 latency | < 30 sec |
| Alert delivery | < 1 min после проверки |
| Data freshness | Каждая пара проверяется 1×/день ±2ч |
