"""Monthly call counter for the Google Places tier.

The counter lives in Supabase, so it survives a cold start and counts every
instance that serves a request. It is a guard, not a ledger: the read-modify-write
can undercount when two searches land at the same instant, and a Supabase failure
must not take the clinic finder down with it, so an unreadable counter counts as
zero and lets the search through.

Table (one row per month, created outside this code):

    create table if not exists places_usage (
        month text primary key,
        calls integer not null default 0,
        updated_at timestamptz not null default now()
    );
"""

import logging
import os
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger("dermassist.places_usage")

TABLE = "places_usage"
DEFAULT_CAP = 32000  # India Text Search Pro cap is 35,000/month; stay under it.
WARN_RATIO = 0.8


def month_key(now: Optional[datetime] = None) -> str:
    """The UTC month the counter is keyed by, e.g. "2026-12"."""
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m")


class PlacesUsage:
    """Reads and increments the monthly Places call counter."""

    def __init__(self, client: Any = None, cap: Optional[int] = None) -> None:
        self._client = client
        if cap is None:
            try:
                cap = int(os.getenv("PLACES_MONTHLY_CAP", str(DEFAULT_CAP)))
            except ValueError:
                cap = DEFAULT_CAP
        self.cap = max(1, cap)
        self._warned = False

    def calls_this_month(self, month: Optional[str] = None) -> int:
        """Calls recorded for this month, or 0 when the counter cannot be read."""
        if self._client is None:
            return 0
        try:
            response = (
                self._client.table(TABLE)
                .select("calls")
                .eq("month", month or month_key())
                .limit(1)
                .execute()
            )
            rows = getattr(response, "data", None) or []
            return int(rows[0].get("calls") or 0) if rows else 0
        except Exception as exc:  # noqa: BLE001 - a broken counter must not break search
            logger.warning("places_usage read failed (%s); counting as 0", exc)
            return 0

    def warn_if_near_cap(self, calls: int) -> None:
        """Log once when the month crosses the warning line."""
        if self._warned or not self.cap:
            return
        if calls >= int(self.cap * WARN_RATIO):
            self._warned = True
            logger.warning(
                "places_usage at %d%% of the monthly cap (%d/%d)",
                int(100 * calls / self.cap),
                calls,
                self.cap,
            )

    def record_call(self, calls_before: int, month: Optional[str] = None) -> int:
        """Store calls_before + 1 and return the new value."""
        calls = calls_before + 1
        if self._client is None:
            return calls
        try:
            self._client.table(TABLE).upsert(
                {
                    "month": month or month_key(),
                    "calls": calls,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            ).execute()
        except Exception as exc:  # noqa: BLE001 - the search already happened
            logger.warning("places_usage write failed (%s)", exc)
        return calls
