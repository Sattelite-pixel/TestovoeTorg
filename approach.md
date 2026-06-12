# Лог подхода (approach.md)

> Честный журнал: что пробовали → почему не сработало → что сделали.

---

## Итерация 1: Простой HTTP-запрос (requests / urllib)

**Что делали:**  
Открывали `https://www.ozon.ru/search/?text=...` через `urllib` и `curl_cffi` с User-Agent Chrome.

**Результат:**  
HTTP 307 redirect loop или HTTP 403 с `"incidentId"` (Fab/antibot).

**Почему не сработало:**  
Ozon проверяет TLS fingerprint, cookies, JavaScript-challenge. Простой HTTP без браузерной сессии блокируется сразу.

**Промпт AI:**  
> «How to scrape Ozon search results in Python without getting blocked?»

**Из ответа использовали:**  
Подтверждение, что нужен browser automation или internal API с валидными cookies.

---

## Итерация 2: composer-api напрямую (без браузера)

**Что делали:**  
Запрос к `https://www.ozon.ru/api/composer-api.bx/page/json/v2?url=/search/?text=...` через `curl_cffi`.

**Результат:**  
403 с JSON `incidentId` — даже с impersonate Chrome.

**Почему не сработало:**  
API требует cookies после прохождения antibot challenge на главной странице.

**Промпт AI:**  
> «Ozon composer-api.bx page json v2 search endpoint example»

**Из ответа использовали:**  
Структуру endpoint и имя виджета `tileGridDesktop` (из gist и Apify scraper docs).

---

## Итерация 3: Playwright headless

**Что делали:**  
Playwright Chromium headless, `navigator.webdriver` patch, реалистичный UA.

**Результат:**  
Страница «Подождите, идёт загрузка» / «Antibot Challenge Page», 0 product links, API 403.

**Почему не сработало:**  
Ozon детектирует headless Playwright по множеству сигналов (WebGL, headless flags, отсутствие plugins).

**Промпт AI:**  
> «Playwright bypass Ozon antibot 2025»

**Из ответа использовали:**  
Идею fresh browser per request (ozon-mcp-server), `--disable-blink-features=AutomationControlled`.

---

## Итерация 4: Playwright headed + persistent profile ✅

**Что делали:**  
`launch_persistent_context(user_data_dir=.browser_profile, headless=False, channel="chrome")`.

**Результат:**  
Antibot проходится за 2–4 сек, composer API возвращает 200, виджет `tileGridDesktop` содержит items с `"id"` = SKU.

**Что сработало:**
- Реальный Chrome вместо bundled Chromium
- Persistent cookies между запусками
- Warm-up через главную страницу ozon.ru

**Промпт AI:**  
> «Extract product IDs from Ozon tileGridDesktop widgetStates JSON»

**Из ответа использовали:**  
Путь парсинга: `widgetStates → tileGridDesktop → items[].id`.

---

## Итерация 5: Пагинация до 100 результатов

**Что делали:**  
Параметр `&page=N` в URL поиска, composer API для каждой страницы.

**Результат:**  
8 товаров на страницу, 12–13 страниц = 96–104 результата. Позиция SKU корректно считается сквозным индексом.

**Промпт AI:**  
> «How many items per page Ozon search results pagination page parameter»

**Из ответа использовали:**  
Подтверждение параметра `page=N` (проверили эмпирически: 8 items/page).

---

## Итерация 6: Проверка через Cursor Browser MCP

**Зачем:**  
Playwright headless не работал, нужно было понять — проблема в IP или в headless.

**Результат:**  
Cursor browser (реальный Chrome пользователя) загрузил выдачу `iphone` без блокировки. composer API из browser context вернул 32 widgetStates.

**Вывод:**  
На машине пользователя Ozon доступен; headless — основная причина блокировок в dev-окружении.

---

## Что меняли руками (не из AI)

| Изменение | Причина |
|-----------|---------|
| `headless=False` по умолчанию | AI предлагал headless для CI — не работает с Ozon |
| Случайные delay 1.5–3.5 сек | AI давал фиксированный sleep 2 сек — добавил random для естественности |
| Fallback `channel=chrome` → bundled Chromium | На машинах без Chrome нужен fallback |
| Извлечение SKU из `items[].id`, не из regex по всему JSON | AI regex ловил widget IDs (7278490), не product IDs |
| PowerShell-совместимые команды в README | Windows у пользователя, `&&` не работает в PS |
| `.gitignore` для `.browser_profile/` | Cookies не должны попасть в git |

---

## Финальная архитектура решения

```
CLI (main.py)
    → OzonBrowserSession (Playwright persistent context)
        → warm-up ozon.ru
    → OzonSearchParser
        → composer API page 1..N
        → tileGridDesktop.items[].id
        → match SKU → JSON result
```

---

## Промпты, которые дали наибольшую пользу

1. **«Ozon composer-api.bx tileGridDesktop widgetStates structure»** — нашли формат данных
2. **«Playwright launch_persistent_context antibot bypass e-commerce»** — persistent profile
3. **«Design Celery architecture 10000 web scraping tasks per day PostgreSQL Telegram alerts»** — architecture.md
4. **«Ozon product URL SKU vs product id which is артикул»** — подтвердили, что число в URL = SKU для задачи

---

## Что не успели / ограничения

- **Headless CI:** без residential proxy нестабилен; в README помечено как ⚠️
- **Скринкаст:** нужно записать пользователю вручную
- **Unit-тесты с mock API:** не добавляли — нет смысла без реального antibot flow
- **Прокси:** не интегрировали в MVP — описано в architecture.md для масштаба

---

## Результаты stability test

Команда:
```bash
python run_stability.py --query "iphone" --sku "1185261285" --interval 30 --runs 3
```

**Фактический результат:** 3/3 success, position=2 во всех запусках (2026-06-12T22:42–22:43). Логи в `stability_results/summary.json`.

---

## Временная шкала

| Время | Действие |
|-------|----------|
| 0:00 | Изучение ТЗ, создание репозитория |
| 0:30 | Итерации 1–3 (HTTP, API, headless) — все заблокированы |
| 1:00 | Итерация 4 (persistent headed Chrome) — прорыв |
| 1:30 | Пагинация, CLI, JSON output |
| 2:00 | Stability runner, документация |
| 2:30 | Git commits, push |
