"""Whether the head unit is on, read from the cloud's own time stamps.

The cloud keeps two kinds of word about the ignition: the flags `acc` and
`isonline`, and the stamps `acc_on` / `acc_off` (milliseconds) of the last edge
it heard each way. The flags lag: on 2026-11-28 the unit had been on for twelve
minutes -- `acc_on` 20:43:17, a position at 20:43:27 -- while `acc` still read
"off" and `isonline` "0", so every camera without a kept picture was
unavailable and the car showed as not connected. The stamps were right.

Nothing here imports Home Assistant, so the tests load this file on its own.
"""
from __future__ import annotations

from typing import Any

# A stamp that says "on" is believed this long. No drive lasts longer, and it
# bounds the one case the stamps get wrong: the car going off out of coverage,
# so the cloud never hears the "off".
STAMP_ON_LIMIT = 12 * 3600


def epoch(value: Any) -> float | None:
    """One of the cloud's millisecond stamps, as epoch seconds."""
    try:
        stamp = float(value)
    except (TypeError, ValueError):
        return None
    return stamp / 1000 if stamp > 0 else None


def ignition_by_stamps(state: dict[str, Any], car: dict[str, Any]) -> bool | None:
    """On when the last "on" the cloud heard is newer than the last "off".

    None when either stamp is missing: then only the flags are left.
    """
    on_at = epoch(car.get("acc_on") or state.get("acc_on"))
    off_at = epoch(state.get("acc_off") or car.get("acc_off"))
    if on_at is None or off_at is None:
        return None
    return on_at > off_at


def unit_on(state: dict[str, Any], car: dict[str, Any], now: float) -> bool:
    """The stamps say the ignition is on, and that "on" is not too old to believe."""
    if ignition_by_stamps(state, car) is not True:
        return False
    on_at = epoch(car.get("acc_on") or state.get("acc_on"))
    return on_at is not None and now - on_at < STAMP_ON_LIMIT
