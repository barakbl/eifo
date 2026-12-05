"""The monthly budget breaker.

Kept for paid profiles. The sum is by calendar month (Asia/Jerusalem), so the
pause lifts itself on the 1st with nothing to reset. A profile that costs
nothing, such as the local one, never pauses: its turns add 0.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy.orm import Session

from eifo_api.chat.profiles import Profile
from eifo_api.chat.store import USAGE_TZ, month_spend_micro_usd, month_start
from eifo_core.settings import Settings


def is_free(profile: Profile) -> bool:
    price = profile.price
    return not (price.input or price.cached_read or price.cache_write or price.output)


def paused(session: Session, profile: Profile, settings: Settings, now: dt.datetime) -> bool:
    """Whether Chat is paused for the month: a priced profile at or over the cap."""
    cap = settings.chat.monthly_budget_micro_usd
    if cap <= 0 or is_free(profile):
        return False
    return month_spend_micro_usd(session, now=now) >= cap


def seconds_to_resume(now: dt.datetime) -> int:
    """Seconds until the 1st of next month, Asia/Jerusalem."""
    first = month_start(now)
    following = (first + dt.timedelta(days=32)).replace(day=1)
    moment = now if now.tzinfo is not None else now.replace(tzinfo=dt.UTC)
    end = dt.datetime.combine(following, dt.time.min, tzinfo=USAGE_TZ)
    return max(1, int((end - moment).total_seconds()))
