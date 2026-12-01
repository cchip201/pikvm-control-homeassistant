"""Fan Speed (percent) and Fan RPM sensors: one unit each, and the existing entity survives the update."""
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.pikvm_custom.const import DOMAIN
from custom_components.pikvm_custom.sensor import fan_percent, fan_rpm

ENTRY_ID = "01TESTENTRYPIKVM"


def _info(fan=None, **extra):
    """A /api/info payload; `fan` replaces the whole "fan" key when given."""
    info = {
        "hw": {"health": {"temp": {"cpu": 48.2}}, "throttled": False},
        "system": {"uptime": 3600.0, "kvmd": {"version": "4.156"}, "services": {}},
    }
    if fan is not None:
        info["fan"] = fan
    info.update(extra)
    return info


FAN_BOTH = {"monitored": True, "state": {"fan": {"pwm": 64, "speed": 25}, "hall": {"available": True, "rpm": 1480}}}
FAN_PERCENT_ONLY = {"monitored": True, "state": {"fan": {"pwm": 64, "speed": 25}, "hall": {"available": False, "rpm": 0}}}
FAN_RPM_ONLY = {"monitored": True, "state": {"hall": {"available": True, "rpm": 1480}}}


# ---- the two resolvers ---------------------------------------------------------------------
@pytest.mark.parametrize(
    ("fan", "percent", "rpm"),
    [
        (FAN_BOTH, 25, 1480),
        (FAN_PERCENT_ONLY, 25, None),
        (FAN_RPM_ONLY, None, 1480),
        ({"monitored": True, "state": {"hall": {"available": True, "rpm": 0}}}, None, 0),   # a stopped fan with a hall sensor
        ({"monitored": True, "state": {"hall": {"available": False, "rpm": 0}}}, None, None),   # no hall sensor: 0 means unknown
        ({"monitored": True, "state": {"hall": {"rpm": 900}}}, None, 900),                  # rpm above 0 counts without the flag
        ({"speed": 2200, "enabled": True}, None, 2200),                                      # older firmware / the test mock
        ({"monitored": False, "state": None}, None, None),                                   # no fan monitored: state is null
        ({"state": {"fan": {"speed": True}, "hall": {"rpm": "fast"}}}, None, None),         # not numbers
    ],
)
def test_resolvers(fan, percent, rpm):
    info = _info(fan)
    assert fan_percent(info) == percent
    assert fan_rpm(info) == rpm


def test_resolvers_without_a_fan_key():
    assert fan_percent(_info()) is None
    assert fan_rpm(_info()) is None


# ---- through Home Assistant ----------------------------------------------------------------
def _entry():
    return MockConfigEntry(
        domain=DOMAIN,
        entry_id=ENTRY_ID,
        title="PiKVM (pikvm.test)",
        data={"host": "pikvm.test", "username": "admin", "password": "x", "verify_ssl": False},
    )


async def _setup(hass, entry, info, registry_entries=()):
    """Set the entry up against a client that returns `info`; returns the mocked client."""
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    for suffix, kwargs in registry_entries:
        registry.async_get_or_create("sensor", DOMAIN, f"{ENTRY_ID}_{suffix}", config_entry=entry, **kwargs)
    client = AsyncMock()
    client.get_atx_state.return_value = {"leds": {"power": True, "hdd": False}}
    client.get_system_info.return_value = info
    with patch("custom_components.pikvm_custom.PiKVMClient", return_value=client):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return client


def _entity_id(hass, suffix):
    return er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{ENTRY_ID}_{suffix}")


async def test_existing_fan_speed_entity_keeps_id_unit_and_state(hass):
    """An install that already has the entity: same unique id, same entity_id, percent unit."""
    entry = _entry()
    await _setup(hass, entry, _info(FAN_BOTH),
                 registry_entries=[("fan_speed", {"suggested_object_id": "smstoragepikvmcontrol_fan_speed"})])
    assert _entity_id(hass, "fan_speed") == "sensor.smstoragepikvmcontrol_fan_speed"
    state = hass.states.get("sensor.smstoragepikvmcontrol_fan_speed")
    assert state.state == "25"
    assert state.attributes["unit_of_measurement"] == "%"
    assert state.attributes["state_class"] == "measurement"


async def test_fan_speed_unit_never_changes_while_running(hass):
    """The unit is "%" from the first state write and stays "%" when the device stops reporting a percent."""
    entry = _entry()
    client = await _setup(hass, entry, _info(FAN_BOTH))
    entity_id = _entity_id(hass, "fan_speed")
    seen = {hass.states.get(entity_id).attributes["unit_of_measurement"]}

    coordinator = hass.data[DOMAIN][ENTRY_ID]["coordinator"]
    for fan in (FAN_RPM_ONLY, {"speed": 2200}, FAN_PERCENT_ONLY, FAN_BOTH):
        client.get_system_info.return_value = _info(fan)
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        seen.add(hass.states.get(entity_id).attributes["unit_of_measurement"])
    assert seen == {"%"}
    assert hass.states.get(entity_id).state == "25"


async def test_rpm_sensor_is_created_disabled_when_the_device_reports_rpm(hass):
    entry = _entry()
    await _setup(hass, entry, _info(FAN_BOTH))
    entity_id = _entity_id(hass, "fan_rpm")
    assert entity_id is not None
    registry_entry = er.async_get(hass).async_get(entity_id)
    assert registry_entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert registry_entry.original_name == "Fan RPM"
    assert hass.states.get(entity_id) is None            # disabled: no state until the user enables it
    assert hass.states.get(_entity_id(hass, "fan_speed")).state == "25"


async def test_enabled_rpm_sensor_reads_rpm(hass):
    entry = _entry()
    await _setup(hass, entry, _info(FAN_BOTH), registry_entries=[("fan_rpm", {"disabled_by": None})])
    state = hass.states.get(_entity_id(hass, "fan_rpm"))
    assert state.state == "1480"
    assert state.attributes["unit_of_measurement"] == "RPM"
    assert state.attributes["state_class"] == "measurement"


async def test_no_rpm_sensor_when_the_device_reports_none(hass):
    entry = _entry()
    await _setup(hass, entry, _info(FAN_PERCENT_ONLY))
    assert _entity_id(hass, "fan_rpm") is None
    assert hass.states.get(_entity_id(hass, "fan_speed")).state == "25"


async def test_rpm_only_device_keeps_fan_speed_entity_unknown_in_percent(hass):
    """A device that reports RPM only: Fan Speed stays (unknown, "%"), the RPM is on Fan RPM."""
    entry = _entry()
    await _setup(hass, entry, _info(FAN_RPM_ONLY), registry_entries=[("fan_rpm", {"disabled_by": None})])
    speed = hass.states.get(_entity_id(hass, "fan_speed"))
    assert speed.state == "unknown"
    assert speed.attributes["unit_of_measurement"] == "%"
    assert hass.states.get(_entity_id(hass, "fan_rpm")).state == "1480"


async def test_pikvm_without_a_fan_sets_up(hass):
    """info.fan.state is null on a PiKVM without a monitored fan: no crash, Fan Speed stays, no Fan RPM."""
    entry = _entry()
    await _setup(hass, entry, _info({"monitored": False, "state": None}))
    assert hass.states.get(_entity_id(hass, "fan_speed")).state == "unknown"
    assert _entity_id(hass, "fan_rpm") is None
