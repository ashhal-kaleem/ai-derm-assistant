#!/usr/bin/env python3
"""Automated Daily Backup Script for DermAssist AI Supabase Database.

Dumps public tables (scans, lesion_visits) to a timestamped, gzip-compressed
JSON backup file. Implements a 30-day retention pruning policy.
"""

import gzip
import json
import logging
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

try:
    from dotenv import load_dotenv
    load_dotenv(PROJECT_ROOT / "backend" / ".env")
    load_dotenv(PROJECT_ROOT / ".env")
except ImportError:
    pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("backup_supabase")


def fetch_table_data(supabase_client: Any, table_name: str, batch_size: int = 1000) -> List[Dict[str, Any]]:
    """Fetch all rows from a Supabase table in batches."""
    all_rows: List[Dict[str, Any]] = []
    offset = 0

    while True:
        try:
            res = (
                supabase_client.table(table_name)
                .select("*")
                .range(offset, offset + batch_size - 1)
                .execute()
            )
            rows = res.data or []
            if not rows:
                break
            all_rows.extend(rows)
            if len(rows) < batch_size:
                break
            offset += batch_size
        except Exception as exc:
            logger.error(f"Error fetching table '{table_name}' at offset {offset}: {exc}")
            raise

    logger.info(f"Retrieved {len(all_rows)} records from table '{table_name}'.")
    return all_rows


def prune_old_backups(backup_dir: Path, retention_days: int = 30) -> None:
    """Delete backups older than the retention period."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    for p in backup_dir.glob("dermassist_backup_*.json.gz"):
        try:
            mtime = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc)
            if mtime < cutoff:
                logger.info(f"Pruning old backup: {p.name} (modified: {mtime.isoformat()})")
                p.unlink()
        except Exception as exc:
            logger.warning(f"Failed to prune {p.name}: {exc}")


def run_backup(
    output_dir: Optional[Path] = None,
    retention_days: int = 30,
    allow_mock: bool = False,
) -> Path:
    """Execute full database backup."""
    supabase_url = os.getenv("SUPABASE_URL")
    supabase_key = os.getenv("SUPABASE_KEY")

    if not supabase_url or not supabase_key:
        if not allow_mock:
            raise RuntimeError(
                "SUPABASE_URL and SUPABASE_KEY must be configured to run database backup "
                "(pass --allow-mock for local dry-run verification)."
            )
        logger.warning("SUPABASE_URL or SUPABASE_KEY not configured. Running mock/local verification.")
        payload = {
            "metadata": {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "status": "mock_backup_no_credentials",
                "tables": ["scans", "lesion_visits"]
            },
            "tables": {
                "scans": [],
                "lesion_visits": []
            }
        }
    else:
        try:
            from supabase import create_client
            client = create_client(supabase_url, supabase_key)
        except Exception as exc:
            logger.error(f"Failed to connect to Supabase: {exc}")
            raise

        scans_data = fetch_table_data(client, "scans")
        visits_data = fetch_table_data(client, "lesion_visits")
        try:
            feedback_data = fetch_table_data(client, "feedback")
        except Exception as exc:
            logger.warning(f"Skipping optional 'feedback' table backup: {exc}")
            feedback_data = []

        payload = {
            "metadata": {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "supabase_url": supabase_url,
                "tables": ["scans", "lesion_visits", "feedback"],
                "counts": {
                    "scans": len(scans_data),
                    "lesion_visits": len(visits_data),
                    "feedback": len(feedback_data),
                }
            },
            "tables": {
                "scans": scans_data,
                "lesion_visits": visits_data,
                "feedback": feedback_data,
            }
        }

    target_dir = output_dir or (PROJECT_ROOT / "backups")
    target_dir.mkdir(parents=True, exist_ok=True)

    timestamp_str = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_file = target_dir / f"dermassist_backup_{timestamp_str}.json.gz"

    raw_json = json.dumps(payload, indent=2, default=str).encode("utf-8")
    with gzip.open(backup_file, "wb") as f:
        f.write(raw_json)

    size_kb = backup_file.stat().st_size / 1024
    logger.info(f"Database backup saved successfully: {backup_file} ({size_kb:.2f} KB)")

    # Run retention pruning
    prune_old_backups(target_dir, retention_days=retention_days)

    return backup_file


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Daily Supabase backup for DermAssist AI")
    parser.add_argument(
        "--allow-mock",
        action="store_true",
        help="Write a local empty mock backup when Supabase credentials are unset.",
    )
    args = parser.parse_args()
    try:
        run_backup(allow_mock=args.allow_mock)
        sys.exit(0)
    except Exception as e:
        logger.error(f"Database backup failed: {e}")
        sys.exit(1)
