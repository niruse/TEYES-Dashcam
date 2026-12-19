"""The diagnostics download never names the car (diagnostics_cars.py).

diagnostics_cars.py imports nothing from Home Assistant, so it is loaded from
its file; the redactor Home Assistant supplies is replaced by one that works
the same way (a listed key's value becomes "**REDACTED**", at any depth).
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

_PATH = Path(__file__).resolve().parents[1] / "custom_components" / "teyes" / "diagnostics_cars.py"
_spec = importlib.util.spec_from_file_location("teyes_diagnostics_cars", _PATH)
diagnostics_cars = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(diagnostics_cars)

CAR, OTHER = "123456789012345", "543210987654321"      # invented device ids
REDACTED = "**REDACTED**"


def redact(data, keys):
    if isinstance(data, dict):
        return {k: REDACTED if k in keys and v not in (None, "") else redact(v, keys)
                for k, v in data.items()}
    if isinstance(data, list):
        return [redact(item, keys) for item in data]
    return data


class FakeTelemetry:
    def __init__(self, raw):
        self.raw = raw


class FakeCoordinator:
    def __init__(self, raw, selected=(CAR,)):
        self.selected = list(selected)
        self.telemetry = {CAR: FakeTelemetry(raw)} if raw is not None else {}
        self.message_count = {CAR: 3}
        self.last_message_at = {CAR: 1795891397.0}

    def car(self, device_id):
        return {"imei": device_id, "sn": "SN-FAKE-1", "name": "Test car",
                "location": "32.1|34.8|0|0|1795891397691", "topic": f"car/{device_id}"}

    def state(self, device_id):
        return {"isonline": "1", "token": "state-token", "owner": int(device_id)}

    def push_connected(self, device_id):
        return True

    def telemetry_fields(self, device_id):
        return {"latitude": 32.1, "longitude": 34.8}


RAW = {
    "type": "location",
    "imei": CAR,
    "data": {"lat": 32.1, "lng": 34.8, "sn": "SN-FAKE-1", "token": "push-token",
             "location": "32.1|34.8|0|0|1795891397691", "from": f"car/{CAR}",
             "list": [{"apikey": "key-fake", "speed": 12}]},
}


def test_the_device_id_is_nowhere_in_the_download():
    result = diagnostics_cars.cars_section(FakeCoordinator(RAW), redact)
    assert list(result) == ["car_1"]
    text = json.dumps(result)
    assert CAR not in text
    for secret in ("SN-FAKE-1", "push-token", "state-token", "key-fake"):
        assert secret not in text


def test_the_raw_message_is_redacted_but_keeps_the_position():
    message = diagnostics_cars.cars_section(FakeCoordinator(RAW), redact)["car_1"]["last_message"]
    assert message["imei"] == REDACTED
    assert message["data"]["sn"] == REDACTED
    assert message["data"]["token"] == REDACTED
    assert message["data"]["list"][0] == {"apikey": REDACTED, "speed": 12}
    assert message["data"]["lat"] == 32.1 and message["data"]["lng"] == 34.8
    assert message["data"]["location"] == "32.1|34.8|0|0|1795891397691"
    assert message["data"]["from"] == "car/car_1"
    assert message["type"] == "location"


def test_the_record_and_state_stay_redacted_as_before():
    car = diagnostics_cars.cars_section(FakeCoordinator(RAW), redact)["car_1"]
    assert car["record"] == {"imei": REDACTED, "sn": REDACTED, "name": "Test car",
                             "location": REDACTED, "topic": "car/car_1"}
    assert car["state"] == {"isonline": "1", "token": REDACTED, "owner": "car_1"}
    assert car["push_connected"] is True
    assert car["messages_received"] == 3
    assert car["last_message_at"] == 1795891397.0
    assert car["telemetry"] == {"latitude": 32.1, "longitude": 34.8}


def test_a_text_message_and_no_message():
    text = diagnostics_cars.cars_section(FakeCoordinator(f"hello {CAR}"), redact)
    assert text["car_1"]["last_message"] == "hello car_1"
    none = diagnostics_cars.cars_section(FakeCoordinator(None), redact)
    assert none["car_1"]["last_message"] is None


def test_cars_are_labelled_in_the_selected_order():
    result = diagnostics_cars.cars_section(FakeCoordinator(RAW, selected=(OTHER, CAR)), redact)
    assert list(result) == ["car_1", "car_2"]
    assert result["car_2"]["last_message"]["data"]["from"] == "car/car_2"
    assert CAR not in json.dumps(result) and OTHER not in json.dumps(result)


def test_identifiers_are_redacted_however_the_key_is_spelt():
    class Coordinator(FakeCoordinator):
        def car(self, device_id):
            return {"id": 4711, "iccid": "89000000000000000001", "title": "Test car",
                    "version": "1.2"}

    raw = {"type": "status", "id": 7,
           "data": {"apiKey": "key-fake", "ucenterToken": "session-fake", "SN": "SN-FAKE-2",
                    "client_id": "app-fake", "ICCID": "89000000000000000002", "acc": 1}}
    car = diagnostics_cars.cars_section(Coordinator(raw), redact)["car_1"]
    assert car["record"] == {"id": REDACTED, "iccid": REDACTED, "title": "Test car",
                             "version": "1.2"}
    assert car["last_message"] == {
        "type": "status", "id": 7,
        "data": {"apiKey": REDACTED, "ucenterToken": REDACTED, "SN": REDACTED,
                 "client_id": REDACTED, "ICCID": REDACTED, "acc": 1}}
