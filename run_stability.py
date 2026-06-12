#!/usr/bin/env python3
"""Run parser 3 times with 30-second interval (Part 2 stability check)."""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


def run_once(query: str, sku: str, headless: bool) -> dict:
    cmd = [
        sys.executable,
        "main.py",
        "--query",
        query,
        "--sku",
        sku,
    ]
    if headless:
        cmd.append("--headless")

    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    stdout = completed.stdout.strip()
    stderr = completed.stderr.strip()

    if completed.returncode != 0:
        return {
            "success": False,
            "returncode": completed.returncode,
            "stdout": stdout,
            "stderr": stderr,
        }

    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError:
        payload = {"raw_output": stdout}

    return {
        "success": True,
        "returncode": 0,
        "result": payload,
        "stderr": stderr,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Stability runner: 3 runs, 30s interval")
    parser.add_argument("--query", "-q", required=True)
    parser.add_argument("--sku", "-s", required=True)
    parser.add_argument("--interval", type=int, default=30, help="Seconds between runs")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--headless", action="store_true")
    parser.add_argument(
        "--output-dir",
        default="stability_results",
        help="Directory to store run logs",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    summary = {
        "query": args.query,
        "sku": args.sku,
        "interval_seconds": args.interval,
        "runs": args.runs,
        "started_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "attempts": [],
    }

    for run_idx in range(1, args.runs + 1):
        logging.info("Run %s/%s", run_idx, args.runs)
        attempt = {
            "run": run_idx,
            "started_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            **run_once(args.query, args.sku, args.headless),
        }
        summary["attempts"].append(attempt)

        run_file = output_dir / f"run_{run_idx}.json"
        run_file.write_text(json.dumps(attempt, ensure_ascii=False, indent=2), encoding="utf-8")
        logging.info("Saved %s (success=%s)", run_file, attempt["success"])

        if run_idx < args.runs:
            logging.info("Waiting %s seconds...", args.interval)
            time.sleep(args.interval)

    success_count = sum(1 for item in summary["attempts"] if item["success"])
    summary["success_count"] = success_count
    summary["finished_at"] = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

    summary_file = output_dir / "summary.json"
    summary_file.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if success_count == args.runs else 1


if __name__ == "__main__":
    raise SystemExit(main())
