"""BMAHS 1.2 occupancy / state helpers."""

from __future__ import annotations

from bmahs.device import Device
from bmahs.messages import Security
from bmahs.protocol import (
    OCCUPANCY_EXCLUSIVE,
    OCCUPANCY_LAST_WINS,
    PROTO,
    normalize_device_state,
    normalize_occupancy,
)


def test_proto_is_1_2() -> None:
    assert PROTO == "bmahs/1.2"


def test_normalize_occupancy() -> None:
    assert normalize_occupancy(None) == OCCUPANCY_EXCLUSIVE
    assert normalize_occupancy("") == OCCUPANCY_EXCLUSIVE
    assert normalize_occupancy("last-wins") == OCCUPANCY_LAST_WINS
    assert normalize_occupancy("LAST_WINS") == OCCUPANCY_LAST_WINS
    assert normalize_occupancy("exclusive") == OCCUPANCY_EXCLUSIVE


def test_normalize_device_state() -> None:
    assert normalize_device_state("registered") == ("online", False)
    assert normalize_device_state("managed") == ("online", True)
    assert normalize_device_state("ui") == ("online", True)
    assert normalize_device_state("managed", busy=False) == ("online", False)
    assert normalize_device_state("online", busy=True) == ("online", True)
    assert normalize_device_state("offline") == ("offline", False)


def test_sec_summary_three_fields() -> None:
    device = Device(id="lamp-1")
    device.apply_announce(
        {
            "id": "lamp-1",
            "security": "lan,none,last-wins",
            "state": "online",
        }
    )
    assert device.occupancy == OCCUPANCY_LAST_WINS
    assert device.requires_occupy is False
    assert device.is_held_by_other("alice") is False


def test_exclusive_held_by_other() -> None:
    device = Device(id="phone-1")
    device.apply_hello(
        {
            "id": "phone-1",
            "state": "managed",
            "holder": "bob",
            "security": {"occupancy": "exclusive", "scope": "lan", "auth": "none"},
        }
    )
    assert device.state == "online"
    assert device.busy is True
    assert device.requires_occupy is True
    assert device.is_held_by_other("alice") is True
    assert device.is_held_by_other("bob") is False


def test_security_default_occupancy() -> None:
    assert Security.from_dict({}).occupancy == OCCUPANCY_EXCLUSIVE
    assert Security.from_dict({"occupancy": "last-wins"}).occupancy == OCCUPANCY_LAST_WINS
