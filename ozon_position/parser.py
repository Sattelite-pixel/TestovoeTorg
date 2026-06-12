"""Search Ozon results via composer API and find SKU position."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from playwright.sync_api import APIResponse, BrowserContext

from ozon_position.browser import OzonBrowserSession

logger = logging.getLogger(__name__)

COMPOSER_API = "https://www.ozon.ru/api/composer-api.bx/page/json/v2"
ITEMS_PER_PAGE = 8
MAX_RESULTS = 100


@dataclass(frozen=True)
class SearchResult:
    query: str
    sku: str
    position: int | str
    page: int | None
    total_checked: int
    timestamp: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "sku": self.sku,
            "position": self.position,
            "page": self.page,
            "total_checked": self.total_checked,
            "timestamp": self.timestamp,
        }


class OzonBlockedError(RuntimeError):
    """Raised when Ozon returns antibot/block response."""


class OzonSearchParser:
    """Find product position in Ozon search results."""

    def __init__(self, session: OzonBrowserSession) -> None:
        self.session = session

    def find_position(self, query: str, sku: str, max_results: int = MAX_RESULTS) -> SearchResult:
        sku = str(sku).strip()
        collected_ids: list[str] = []
        page_num = 1

        while len(collected_ids) < max_results:
            ids = self._fetch_search_page(query, page_num)
            if not ids:
                logger.info("No items on page %s, stopping pagination", page_num)
                break

            for product_id in ids:
                collected_ids.append(product_id)
                if product_id == sku:
                    position = len(collected_ids)
                    result_page = ((position - 1) // ITEMS_PER_PAGE) + 1
                    return self._build_result(
                        query=query,
                        sku=sku,
                        position=position,
                        page=result_page,
                        total_checked=len(collected_ids),
                    )

                if len(collected_ids) >= max_results:
                    break

            page_num += 1
            OzonBrowserSession.human_delay()

        return self._build_result(
            query=query,
            sku=sku,
            position="not_found",
            page=None,
            total_checked=len(collected_ids),
        )

    def _fetch_search_page(self, query: str, page_num: int) -> list[str]:
        search_path = self._build_search_path(query, page_num)
        api_url = f"{COMPOSER_API}?url={quote(search_path, safe='')}"
        referer = f"https://www.ozon.ru{search_path}"

        response = self._get_with_retry(api_url, referer)
        data = response.json()
        return self._extract_product_ids(data)

    def _get_with_retry(self, api_url: str, referer: str, attempts: int = 3) -> APIResponse:
        context = self.session.context
        last_error: Exception | None = None

        for attempt in range(1, attempts + 1):
            try:
                response = context.request.get(
                    api_url,
                    headers={
                        "Accept": "application/json",
                        "Referer": referer,
                    },
                    timeout=30_000,
                )
                if response.status == 200:
                    return response

                if response.status in {403, 429}:
                    logger.warning(
                        "Blocked by Ozon (HTTP %s), attempt %s/%s",
                        response.status,
                        attempt,
                        attempts,
                    )
                    OzonBrowserSession.human_delay(3.0, 6.0)
                    last_error = OzonBlockedError(f"HTTP {response.status}")
                    continue

                body_preview = response.text()[:300]
                raise RuntimeError(f"Unexpected API status {response.status}: {body_preview}")

            except OzonBlockedError as exc:
                last_error = exc
            except Exception as exc:
                last_error = exc
                logger.warning("Request failed (%s), attempt %s/%s", exc, attempt, attempts)
                OzonBrowserSession.human_delay(2.0, 4.0)

        raise RuntimeError(f"Failed to fetch Ozon search page after {attempts} attempts") from last_error

    @staticmethod
    def _build_search_path(query: str, page_num: int) -> str:
        encoded_query = quote(query.strip())
        if page_num <= 1:
            return f"/search/?text={encoded_query}&from_global=true"
        return f"/search/?text={encoded_query}&from_global=true&page={page_num}"

    @staticmethod
    def _extract_product_ids(data: dict[str, Any]) -> list[str]:
        widget_states = data.get("widgetStates", {})
        for widget_name, widget_value in widget_states.items():
            if not widget_name.startswith("tileGridDesktop"):
                continue

            parsed = json.loads(widget_value) if isinstance(widget_value, str) else widget_value
            ids: list[str] = []
            for item in parsed.get("items", []):
                product_id = item.get("id") or item.get("sku")
                if product_id is not None:
                    ids.append(str(product_id))
                else:
                    link = (item.get("action") or {}).get("link", "")
                    match = re.search(r"-(\d+)/?", link)
                    if match:
                        ids.append(match.group(1))
            return ids

        full_text = json.dumps(widget_states, ensure_ascii=False)
        fallback_ids = re.findall(r'"id"\s*:\s*"(\d{6,})"', full_text)
        if fallback_ids:
            seen: set[str] = set()
            ordered: list[str] = []
            for product_id in fallback_ids:
                if product_id not in seen:
                    seen.add(product_id)
                    ordered.append(product_id)
            return ordered

        return []

    @staticmethod
    def _build_result(
        query: str,
        sku: str,
        position: int | str,
        page: int | None,
        total_checked: int,
    ) -> SearchResult:
        return SearchResult(
            query=query,
            sku=sku,
            position=position,
            page=page,
            total_checked=total_checked,
            timestamp=datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        )
