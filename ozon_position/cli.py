"""CLI entry point for Ozon position parser."""

from __future__ import annotations

import argparse
import json
import logging
import sys

from ozon_position.browser import OzonBrowserSession
from ozon_position.parser import OzonSearchParser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Find Ozon product position in search results (positions 1-100)",
    )
    parser.add_argument("--query", "-q", required=True, help="Search query")
    parser.add_argument("--sku", "-s", required=True, help="Product SKU (article)")
    parser.add_argument(
        "--max-results",
        type=int,
        default=100,
        help="Maximum number of search results to inspect (default: 100)",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run browser in headless mode (may trigger Ozon antibot)",
    )
    parser.add_argument(
        "--profile-dir",
        default=".browser_profile",
        help="Directory for persistent browser profile",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Enable debug logging",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    try:
        with OzonBrowserSession(profile_dir=args.profile_dir, headless=args.headless) as session:
            parser = OzonSearchParser(session)
            result = parser.find_position(args.query, args.sku, max_results=args.max_results)
            print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
            return 0
    except Exception as exc:
        logging.error("Parser failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
