"""Official Sony PlayStation Trophy Level (1-999) and game progress calculations."""

from __future__ import annotations

GAME_GRADE_POINTS = {
    "bronze": 15,
    "silver": 30,
    "gold": 90,
    "platinum": 0,
    "unknown": 0,
}

PROFILE_GRADE_POINTS = {
    "bronze": 15,
    "silver": 30,
    "gold": 90,
    "platinum": 300,
    "unknown": 0,
}

# (level_count, points_per_level) covering levels 1..998; level 999 is the cap.
_LEVEL_BANDS: list[tuple[int, int]] = [
    (99, 60),    # Lv 1..99   -> reaches 100 at 5,940 pts
    (100, 90),   # Lv 100..199
    (100, 450),  # Lv 200..299
    (100, 900),  # Lv 300..399
    (100, 1350), # Lv 400..499
    (100, 1800), # Lv 500..599
    (100, 2250), # Lv 600..699
    (100, 2700), # Lv 700..799
    (100, 3150), # Lv 800..899
    (99, 3600),  # Lv 900..998 -> reaches 999
]


def game_progress_pct(trophies: list[dict]) -> int:
    """Calculate single-title completion % (0..100, excluding Platinum)."""
    total_pts = 0
    earned_pts = 0
    for t in trophies:
        pts = GAME_GRADE_POINTS.get(str(t.get("grade") or ""), 0)
        total_pts += pts
        if t.get("earned"):
            earned_pts += pts
    if total_pts <= 0:
        return 0
    return min(100, (earned_pts * 100) // total_pts)


def level_tier(level: int) -> str:
    if level >= 999:
        return "platinum"
    if level >= 600:
        return "gold"
    if level >= 300:
        return "silver"
    return "bronze"


def compute_trophy_level(bronze: int, silver: int, gold: int, platinum: int) -> dict:
    """Compute official PlayStation trophy level (1..999), tier, and progress to next level."""
    points = (
        max(0, bronze) * PROFILE_GRADE_POINTS["bronze"]
        + max(0, silver) * PROFILE_GRADE_POINTS["silver"]
        + max(0, gold) * PROFILE_GRADE_POINTS["gold"]
        + max(0, platinum) * PROFILE_GRADE_POINTS["platinum"]
    )

    level = 1
    remaining = points
    next_step = 60

    for count, step in _LEVEL_BANDS:
        band_total = count * step
        if remaining >= band_total:
            remaining -= band_total
            level += count
        else:
            gained = remaining // step
            level += gained
            remaining -= gained * step
            next_step = step
            break
    else:
        level = 999
        remaining = 0
        next_step = 0

    progress_pct = 100 if level >= 999 or next_step <= 0 else int((remaining * 100) // next_step)
    return {
        "level": level,
        "tier": level_tier(level),
        "progress_pct": progress_pct,
        "points": points,
        "points_into_level": remaining,
        "next_level_points": next_step,
    }
