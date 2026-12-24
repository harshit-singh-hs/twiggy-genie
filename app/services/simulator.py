"""Moves orders along without a background job: status depends only on time since placing."""

from datetime import datetime, timedelta

# Seconds after placing. Sped up so a whole delivery can be watched in 3 minutes.
STAGES = [
    ("PLACED", 0),
    ("ACCEPTED", 20),
    ("PREPARING", 60),
    ("OUT_FOR_DELIVERY", 120),
    ("DELIVERED", 180),
]
CANCELLABLE = {"PLACED", "ACCEPTED"}
FINISHED = {"DELIVERED", "CANCELLED"}


def timeline(placed_at: datetime, cancelled_at: datetime | None, now: datetime) -> list[tuple[str, datetime]]:
    """Every status reached so far, with the time it was reached."""
    end = cancelled_at or now
    reached = [(name, placed_at + timedelta(seconds=s)) for name, s in STAGES]
    # The first stage always counts, even if two servers' clocks differ slightly.
    reached = reached[:1] + [(name, at) for name, at in reached[1:] if at <= end]
    if cancelled_at:
        reached.append(("CANCELLED", cancelled_at))
    return reached
