"""Whether the head unit is on, read from the cloud's own time stamps.

The cloud keeps two kinds of word about the ignition: the flags `acc` and
`isonline`, and the stamps `acc_on` / `acc_off` (milliseconds) of the last edge
it heard each way. The flags lag: on 2026-11-28 the unit had been on for twelve
minutes -- `acc_on` 20:43:17, a position at 20:43:27 -- while `acc` still read
"off" and `isonline` "0", so every camera without a kept picture was
unavailable and the car showed as not connected. The stamps were right.

The stamps get one case wrong: an "off" the cloud did not stamp. On 2026-11-29
the car went off at 08:16 -- `acc` "off", `isonline` "0", the record last
written 08:16:36 -- and `acc_off` stayed at 08:06:34, older than `acc_on`
(08:11:51), so the car showed as connected for hours. A unit that is on keeps
giving signs of life (positions, its record being written, pushes). So an "on"
by the stamps that the flags deny is believed only while the last sign of life
is recent.

Nothing here imports Home Assistant, so the tests load this file on its own.
"""
from __future__ import annotations

from typing import Any

# A stamp that says "on" is believed this long. No drive lasts longer, and it
# bounds the one case the stamps get wrong: the car going off out of coverage,
# so the cloud never hears the "off".
STAMP_ON_LIMIT = 12 * 3600
# An "on" by the stamps that the flags deny is believed this long after the last
# sign of life. Parked with the unit on it has been silent for 12 minutes.
QUIET_LIMIT = 30 * 60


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


def last_sign(state: dict[str, Any], car: dict[str, Any]) -> float | None:
    """When the cloud last heard anything from the unit: the last "on", the last
    position, the last time its record was written. Epoch seconds."""
    signs = [epoch(car.get("acc_on") or state.get("acc_on"))]
    location = str(car.get("location") or "")
    if "|" in location:
        signs.append(epoch(location.rsplit("|", 1)[1]))
    try:
        written = float(car.get("updateTime"))
        signs.append(written if written > 0 else None)
    except (TypeError, ValueError):
        pass
    signs = [s for s in signs if s is not None]
    return max(signs) if signs else None


def flags_say_off(state: dict[str, Any], car: dict[str, Any]) -> bool:
    """Both flags, wherever they are given, say the unit is off."""
    acc = [str(r.get("acc")).lower() for r in (state, car) if r.get("acc") not in (None, "")]
    online = [str(r.get("isonline")) for r in (state, car) if r.get("isonline") not in (None, "")]
    return (bool(acc) and all(a in ("off", "0", "false") for a in acc)
            and not any(o in ("1", "true", "True") for o in online))


def missed_off(state: dict[str, Any], car: dict[str, Any], now: float,
               seen: float | None = None) -> bool:
    """The stamps say "on", the flags deny it, and there has been no sign of life
    for QUIET_LIMIT: an "off" the cloud never stamped.

    seen: when this side last heard the unit itself (epoch seconds), if it did.
    """
    if ignition_by_stamps(state, car) is not True or not flags_say_off(state, car):
        return False
    signs = [s for s in (last_sign(state, car), seen) if s is not None]
    return bool(signs) and now - max(signs) > QUIET_LIMIT


def ignition_now(state: dict[str, Any], car: dict[str, Any], now: float,
                 seen: float | None = None) -> bool | None:
    """The ignition by the stamps, with the missed "off" taken care of."""
    return False if missed_off(state, car, now, seen) else ignition_by_stamps(state, car)


def unit_on(state: dict[str, Any], car: dict[str, Any], now: float,
            seen: float | None = None) -> bool:
    """The stamps say the ignition is on, and that "on" can still be believed."""
    if ignition_now(state, car, now, seen) is not True:
        return False
    on_at = epoch(car.get("acc_on") or state.get("acc_on"))
    return on_at is not None and now - on_at < STAMP_ON_LIMIT
