"""The telemetry socket's reconnect delay starts over after a good connection (mqtt.py).

mqtt.py needs only three names from aiohttp and one constant from the package,
so it is loaded from its file with stand-ins for both; no network, no Home
Assistant. The broker is a fake that plays one scripted session per connection.
"""
from __future__ import annotations

import asyncio
import enum
import importlib.util
import logging
import sys
import types
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "custom_components" / "teyes" / "mqtt.py"
_PACKAGE = "teyes_mqtt_under_test"


class WSMsgType(enum.Enum):
    BINARY = 2
    CLOSE = 8
    CLOSING = 256
    CLOSED = 257
    ERROR = 258


def _load():
    aiohttp = types.ModuleType("aiohttp")
    aiohttp.WSMsgType = WSMsgType
    aiohttp.ClientSession = object
    aiohttp.ClientWebSocketResponse = object
    package = types.ModuleType(_PACKAGE)
    package.__path__ = []
    const = types.ModuleType(f"{_PACKAGE}.const")
    const.MQTT_KEEPALIVE = 10
    stand_ins = {"aiohttp": aiohttp, _PACKAGE: package, f"{_PACKAGE}.const": const}
    saved = {name: sys.modules.get(name) for name in stand_ins}
    sys.modules.update(stand_ins)
    try:
        spec = importlib.util.spec_from_file_location(f"{_PACKAGE}.mqtt", _PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        for name, old in saved.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old
    return module


mqtt = _load()

GOOD = "good"        # CONNACK 0, SUBACK, then the socket closes
REFUSED = "refused"  # CONNACK 5: the broker refuses the credentials
DEAD = "dead"        # the socket closes before any CONNACK


class Message:
    def __init__(self, type_, data=b""):
        self.type = type_
        self.data = data


class FakeSocket:
    def __init__(self, kind):
        self.closed = False
        self._messages = []
        if kind == GOOD:
            self._messages.append(Message(WSMsgType.BINARY, mqtt._packet(mqtt.CONNACK, 0, b"\x00\x00")))
            self._messages.append(Message(WSMsgType.BINARY, mqtt._packet(mqtt.SUBACK, 0, b"\x00\x01\x00")))
        elif kind == REFUSED:
            self._messages.append(Message(WSMsgType.BINARY, mqtt._packet(mqtt.CONNACK, 0, b"\x00\x05")))
        self._messages.append(Message(WSMsgType.CLOSE))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def send_bytes(self, data):
        pass

    async def receive(self):
        return self._messages.pop(0)

    async def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, script):
        self._script = list(script)

    def ws_connect(self, url, **kwargs):
        return FakeSocket(self._script.pop(0))


async def _connection():
    return mqtt.MqttConnection(
        url="wss://broker.invalid/mqtt",
        client_id="app_123456789012345",      # invented device id
        username="123456789012345",
        password="not-a-real-key",
        topics=["carinfo_123456789012345"],
    )


def run(script, monkeypatch):
    """Play one session per script entry; return the delays slept and the connected edges."""
    delays, edges = [], []
    real_sleep = asyncio.sleep

    async def fake_sleep(delay):
        delays.append(delay)
        if len(delays) == len(script):
            raise asyncio.CancelledError
        await real_sleep(0)

    monkeypatch.setattr(mqtt.asyncio, "sleep", fake_sleep)
    client = mqtt.TeyesMqttClient(
        FakeSession(script), _connection, lambda topic, payload: None, edges.append
    )
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(client._run())
    return delays, edges


def warnings(caplog):
    return [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_every_drop_after_a_good_connection_waits_the_short_delay(monkeypatch):
    delays, edges = run([GOOD] * 8, monkeypatch)
    assert delays == [5] * 8
    assert edges == [True, False] * 8


def test_a_socket_that_never_connects_still_backs_off(monkeypatch):
    delays, _ = run([DEAD] * 8, monkeypatch)
    assert delays == [5, 10, 20, 40, 80, 160, 300, 300]


def test_a_good_connection_starts_the_delay_over(monkeypatch):
    delays, _ = run([DEAD, DEAD, DEAD, GOOD, DEAD, DEAD], monkeypatch)
    assert delays == [5, 10, 20, 5, 10, 20]


def test_a_lasting_refusal_backs_off_and_warns_once_at_the_sixth_in_a_row(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    delays, edges = run([REFUSED] * 8, monkeypatch)
    assert delays == [5, 10, 20, 40, 80, 160, 300, 300]
    assert edges == []
    assert len(warnings(caplog)) == 1
    assert "6 times in a row" in warnings(caplog)[0].getMessage()


def test_refusals_around_a_good_connection_are_not_a_run(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    delays, _ = run([REFUSED] * 4 + [GOOD] + [REFUSED] * 4, monkeypatch)
    assert delays == [5, 10, 20, 40, 5, 10, 20, 40, 80]
    assert warnings(caplog) == []


def test_a_second_lasting_refusal_warns_again(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    run([REFUSED] * 6 + [GOOD] + [REFUSED] * 6, monkeypatch)
    assert len(warnings(caplog)) == 2
