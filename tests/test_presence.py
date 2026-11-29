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


# 2026-11-29: off at 08:16 by the flags and the record, but `acc_off` stayed at 08:06:34
MISSED = {"acc": "off", "isonline": "0", "acc_on": "1795932711303", "acc_off": "1795932394809",
          "updateTime": 1795932996, "location": "31.0|34.0|3.49|171.2|1795932720879"}
MISSED_STATE = {"acc": "off", "isonline": "0", "acc_off": "1795932394809"}


def test_an_off_the_cloud_never_stamped():
    assert presence.ignition_by_stamps(MISSED_STATE, MISSED) is True          # what the stamps say
    assert presence.last_sign(MISSED_STATE, MISSED) == 1795932996
    soon, later = 1795932996 + 10 * 60, 1795932996 + 57 * 60                   # 08:26, 09:13
    assert presence.unit_on(MISSED_STATE, MISSED, soon) is True                # may only be lagging flags
    assert presence.missed_off(MISSED_STATE, MISSED, later) is True
    assert presence.ignition_now(MISSED_STATE, MISSED, later) is False
    assert presence.unit_on(MISSED_STATE, MISSED, later) is False


def test_a_push_of_its_own_is_a_sign_of_life():
    later = 1795932996 + 57 * 60
    assert presence.unit_on(MISSED_STATE, MISSED, later, seen=later - 60) is True
    assert presence.unit_on(MISSED_STATE, MISSED, later, seen=later - 3600) is False


def test_flags_that_agree_with_the_stamps_are_not_doubted():
    later = 1795932996 + 5 * 3600
    assert presence.unit_on({}, dict(MISSED, acc="on", isonline="1"), later) is True
    assert presence.unit_on({"isonline": "1"}, dict(MISSED), later) is True    # one flag says on


def test_the_case_of_2026_11_28_still_holds():
    car = {"isonline": "0", "acc": "off", "acc_on": ON, "acc_off": OFF,
           "location": "31.0|34.0|0|0|1795891407000"}
    assert presence.unit_on({"isonline": "0", "acc": "off", "acc_off": OFF}, car, NOW) is True


def test_nothing_to_go_by():
    assert presence.last_sign({}, {}) is None
    assert presence.last_sign({}, {"updateTime": "x", "location": "a"}) is None
    assert presence.flags_say_off({}, {}) is False and presence.missed_off({}, {}, NOW) is False
