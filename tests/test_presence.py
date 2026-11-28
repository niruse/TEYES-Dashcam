"""The cloud's ignition stamps decide whether the unit is on (presence.py).

presence.py imports nothing from Home Assistant, so it is loaded from its file.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "custom_components" / "teyes" / "presence.py"
_spec = importlib.util.spec_from_file_location("teyes_presence", _PATH)
presence = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(presence)

ON, OFF = "1795891397691", "1795805639342"       # the stamps of 2026-11-28: on is a day newer
NOW = 1795891397.691 + 12 * 60                   # twelve minutes after that "on"


def test_the_case_of_2026_11_28():
    state = {"isonline": "0", "acc": "off", "acc_off": OFF}
    car = {"isonline": "0", "acc": "off", "acc_on": ON, "acc_off": OFF}
    assert presence.ignition_by_stamps(state, car) is True
    assert presence.unit_on(state, car, NOW) is True


def test_off_is_newer():
    car = {"acc_on": OFF, "acc_off": ON}
    assert presence.ignition_by_stamps({}, car) is False
    assert presence.unit_on({}, car, NOW) is False


@pytest.mark.parametrize("car", [{}, {"acc_on": ON}, {"acc_off": OFF}, {"acc_on": "", "acc_off": OFF},
                                 {"acc_on": "0", "acc_off": OFF}, {"acc_on": "soon", "acc_off": OFF}])
def test_a_missing_stamp_decides_nothing(car):
    assert presence.ignition_by_stamps({}, car) is None
    assert presence.unit_on({}, car, NOW) is False


def test_the_state_record_s_off_stamp_counts():
    assert presence.ignition_by_stamps({"acc_off": ON}, {"acc_on": OFF}) is False


def test_an_old_on_is_not_believed_for_ever():
    car = {"acc_on": ON, "acc_off": OFF}
    on_at = presence.epoch(ON)
    assert presence.unit_on({}, car, on_at + presence.STAMP_ON_LIMIT - 1) is True
    assert presence.unit_on({}, car, on_at + presence.STAMP_ON_LIMIT + 1) is False


def test_epoch():
    assert presence.epoch("1795891397691") == 1795891397.691
    assert presence.epoch(None) is None and presence.epoch("") is None and presence.epoch(0) is None
