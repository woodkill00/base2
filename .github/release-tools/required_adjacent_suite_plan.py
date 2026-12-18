"""Fail-closed plan for protected adjacent release suites (no browser calls)."""
from __future__ import annotations
import math
import time

ROUTES = {
    "journeys": (360, ("chromium", "firefox-webkit")),
    "volcano": (300, ("chromium",)),
    "workspace": (420, ("chromium", "firefox-webkit")),
}
# Inclusive of bounded child reap and parent receipt emission. This is not
# extra time beyond the immutable command's own timeout.
FINALIZATION = 20

def next_child_budget(suite: str, stage: str, start: float, now: float, reserve: int = FINALIZATION) -> int:
    limit, stages = ROUTES[suite]
    if stage not in stages or type(reserve) is not int or reserve < FINALIZATION:
        raise ValueError("adjacent-route-or-reserve-invalid")
    if not all(math.isfinite(t) for t in (start, now)) or now < start:
        raise ValueError("adjacent-monotonic-clock-invalid")
    remaining = math.floor(limit - (now - start) - reserve)
    return max(0, remaining)

def new_attempt_clock() -> float:
    return time.monotonic()
