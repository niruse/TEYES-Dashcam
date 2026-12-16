"""The head unit's speed is in m/s; the sensor shows km/h (telemetry.py)."""
from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parents[1] / "custom_components" / "teyes"


@pytest.fixture(scope="module")
def telemetry():
    package = types.ModuleType("teyes_pkg")
    package.__path__ = [str(_BASE)]
    sys.modules["teyes_pkg"] = package
    for name in ("const", "telemetry"):
        spec = importlib.util.spec_from_file_location(f"teyes_pkg.{name}", _BASE / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[f"teyes_pkg.{name}"] = module
        spec.loader.exec_module(module)
    return module


def test_location_field(telemetry):
    reading = telemetry.parse_location_field("10.5|20.5|4.26|174|1797350751765", "wgs84")
    assert reading["speed"] == 15.3


def test_live_message(telemetry):
    reading = telemetry.normalise({"lat": 10.5, "lng": 20.5, "speed": "27.71"}, "wgs84")
    assert reading.fields["speed"] == 99.8


def test_no_speed(telemetry):
    assert "speed" not in telemetry.normalise({"lat": 10.5, "lng": 20.5}, "wgs84").fields
