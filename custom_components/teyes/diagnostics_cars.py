"""The per-car part of the diagnostics download.

A diagnostics file is what gets attached to a public issue, so nothing in it
may name the car. This imports nothing from Home Assistant (the redactor is
passed in), so it is tested from its file.
"""
from __future__ import annotations

from typing import Any, Callable

# The car's own MQTT credentials, and anything that identifies the account,
# the car or its SIM. Names are compared in lower case without `_` or `-`
# (see `_listed`): the payloads are not documented and spell them both ways.
REDACT_CAR = {
    "accesstoken",
    "apikey",
    "apiname",
    "carid",
    "clientid",
    "deviceid",
    "iccid",
    "id",
    "imei",
    "location",
    "password",
    "sessiontoken",
    "sn",
    "snum",
    "token",
    "ucentertoken",
    "uid",
    "xlh",
}
# The raw payload is where a new field is spotted; it keeps the car's
# position, which the tracker already exposes anyway, and its `id` fields
# (a device id among them is still swapped for the car's label).
REDACT_MESSAGE = REDACT_CAR - {"location", "id"}

Redact = Callable[[Any, set[str]], Any]


def _listed(value: Any, names: set[str]) -> set[str]:
    """The keys in `value`, as they are spelt there, that `names` covers."""
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str) and key.lower().replace("_", "").replace("-", "") in names:
                found.add(key)
            else:
                found |= _listed(item, names)
    elif isinstance(value, (list, tuple)):
        for item in value:
            found |= _listed(item, names)
    return found


def _redacted(value: Any, names: set[str], redact: Redact) -> Any:
    """`value` with every key `names` covers redacted, however it is spelt."""
    return redact(value, _listed(value, names))


def _without_ids(value: Any, labels: dict[str, str]) -> Any:
    """Swap every device id for its label, wherever it sits in `value`.

    The id is also the car's MQTT username and topic, so it turns up under
    names no key list can foresee.
    """
    if isinstance(value, dict):
        return {
            _without_ids(key, labels) if isinstance(key, str) else key: _without_ids(item, labels)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_without_ids(item, labels) for item in value]
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return labels.get(str(value), value)
    if isinstance(value, str):
        for device_id, label in labels.items():
            value = value.replace(device_id, label)
    return value


def cars_section(coordinator: Any, redact: Redact) -> dict[str, Any]:
    """Each selected car under a neutral label (`car_1`, `car_2`, …)."""
    labels = {
        str(device_id): f"car_{index}"
        for index, device_id in enumerate(coordinator.selected, start=1)
        if str(device_id)
    }
    cars: dict[str, Any] = {}
    for index, device_id in enumerate(coordinator.selected, start=1):
        telemetry = coordinator.telemetry.get(device_id)
        raw = telemetry.raw if telemetry else None
        if isinstance(raw, (dict, list)):
            raw = _redacted(raw, REDACT_MESSAGE, redact)
        cars[f"car_{index}"] = {
            "record": _redacted(coordinator.car(device_id), REDACT_CAR, redact),
            "state": _redacted(coordinator.state(device_id), REDACT_CAR, redact),
            "push_connected": coordinator.push_connected(device_id),
            "messages_received": coordinator.message_count.get(device_id, 0),
            "last_message_at": coordinator.last_message_at.get(device_id),
            "telemetry": coordinator.telemetry_fields(device_id),
            "last_message": raw,
        }
    return _without_ids(cars, labels)
