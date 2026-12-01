"""Support for PiKVM sensors."""
from __future__ import annotations
from datetime import timedelta
import logging
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import CONF_HOST, DOMAIN
from .coordinator import PiKVMDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

# The RPM sensor keeps its own unit string: the README has always documented "RPM".
UNIT_RPM = "RPM"


def _dict(value: Any) -> dict:
    """Return value when it is a dict, else an empty dict (a PiKVM without a fan reports null)."""
    return value if isinstance(value, dict) else {}


def _number(value: Any) -> int | float | None:
    """Return value when it is a real number (not a bool), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def fan_percent(info: dict) -> int | float | None:
    """Fan duty in percent, as the PiKVM fan controller reports it (info.fan.state.fan.speed)."""
    state = _dict(_dict(info.get("fan")).get("state"))
    return _number(_dict(state.get("fan")).get("speed"))


def fan_rpm(info: dict) -> int | float | None:
    """Fan rotation in RPM from the hall sensor (info.fan.state.hall.rpm).

    A reading of 0 counts only when the hall sensor says it is available (a stopped fan), because a
    PiKVM without the sensor reports 0 as well. Older firmware and the test mock put the speed straight
    under info.fan.speed; that value is RPM.
    """
    fan = _dict(info.get("fan"))
    hall = _dict(_dict(fan.get("state")).get("hall"))
    rpm = _number(hall.get("rpm"))
    if rpm is not None and (rpm > 0 or hall.get("available") is True):
        return rpm
    return _number(fan.get("speed"))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the PiKVM sensor platform."""
    data = hass.data[DOMAIN][entry.entry_id]
    coordinator: PiKVMDataUpdateCoordinator = data["coordinator"]
    host: str = entry.data[CONF_HOST]

    sensors = [
        # CPU Temperature
        PiKVMSensor(
            coordinator, entry, host, "CPU Temperature", "cpu_temp",
            ["info", "hw", "temp", "cpu"], SensorDeviceClass.TEMPERATURE,
            SensorStateClass.MEASUREMENT, UnitOfTemperature.CELSIUS
        ),
        # Fan Speed: always percent. The unique id "fan_speed" is the one every existing install
        # already has, so that entity keeps its entity_id, history and statistics.
        PiKVMSensor(
            coordinator, entry, host, "Fan Speed", "fan_speed",
            ["info", "fan", "speed"], None,
            SensorStateClass.MEASUREMENT, PERCENTAGE, "mdi:fan"
        ),
        # System Uptime (calculated as boot timestamp)
        PiKVMTimestampSensor(
            coordinator, entry, host, "Boot Time", "boot_time",
            ["info", "system", "uptime"], SensorDeviceClass.TIMESTAMP
        ),
        # KVMD Version
        PiKVMSensor(
            coordinator, entry, host, "KVMD Version", "kvmd_version",
            ["info", "system", "kvmd", "version"], None,
            None, None, "mdi:information-outline"
        ),
    ]

    # Fan RPM: its own sensor, created only when the PiKVM reports a rotation speed. It is disabled
    # by default, so enabling it is the user's choice.
    info = (coordinator.data or {}).get("info", {})
    if fan_rpm(info) is not None:
        sensors.append(
            PiKVMSensor(
                coordinator, entry, host, "Fan RPM", "fan_rpm",
                ["info", "fan", "state", "hall", "rpm"], None,
                SensorStateClass.MEASUREMENT, UNIT_RPM, "mdi:fan",
                enabled_default=False,
            )
        )

    async_add_entities(sensors)

class PiKVMSensor(CoordinatorEntity[PiKVMDataUpdateCoordinator], SensorEntity):
    """Representation of a generic PiKVM sensor."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: PiKVMDataUpdateCoordinator,
        entry: ConfigEntry,
        host: str,
        name: str,
        unique_id_suffix: str,
        data_path: list[str],
        device_class: SensorDeviceClass | None = None,
        state_class: SensorStateClass | None = None,
        native_unit_of_measurement: str | None = None,
        icon: str | None = None,
        enabled_default: bool = True,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._entry = entry
        self._host = host
        self._attr_name = name
        self._unique_id_suffix = unique_id_suffix
        self._data_path = data_path
        self._attr_device_class = device_class
        self._attr_state_class = state_class
        self._attr_native_unit_of_measurement = native_unit_of_measurement
        self._attr_icon = icon
        self._attr_entity_registry_enabled_default = enabled_default

    @property
    def unique_id(self) -> str:
        """Return unique ID."""
        return f"{self._entry.entry_id}_{self._unique_id_suffix}"

    @property
    def native_value(self) -> str | int | float | None:
        """Return the state of the sensor."""
        if not self.coordinator.data:
            return None
        
        info = self.coordinator.data.get("info", {})
        
        # CPU Temperature Robust Resolver
        if self._unique_id_suffix == "cpu_temp":
            cpu_temp = info.get("hw", {}).get("health", {}).get("temp", {}).get("cpu")
            if cpu_temp is not None:
                return cpu_temp
            cpu_temp = info.get("fan", {}).get("state", {}).get("temp", {}).get("real")
            if cpu_temp is not None:
                return cpu_temp
            cpu_temp = info.get("hw", {}).get("temp", {}).get("cpu")
            if cpu_temp is not None:
                return cpu_temp
                
        # Fan sensors: one unit each, never switched while running
        if self._unique_id_suffix == "fan_speed":
            return fan_percent(info)
        if self._unique_id_suffix == "fan_rpm":
            return fan_rpm(info)

        # Standard Fallback Path Resolution
        val = self.coordinator.data
        for key in self._data_path:
            if not isinstance(val, dict):
                return None
            val = val.get(key)
        return val


    @property
    def device_info(self) -> DeviceInfo:
        """Return device details."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._entry.entry_id)},
            name=f"PiKVM ({self._host})",
            manufacturer="PiKVM",
            model="PiKVM V3/V4",
            configuration_url=f"https://{self._host}",
        )

class PiKVMTimestampSensor(PiKVMSensor):
    """Representation of a PiKVM timestamp sensor (calculates boot time dynamically)."""

    @property
    def native_value(self) -> str | None:
        """Return boot timestamp value."""
        if not self.coordinator.data:
            return None
            
        info = self.coordinator.data.get("info", {})
        uptime_seconds = info.get("fan", {}).get("state", {}).get("service", {}).get("now_ts")
        if uptime_seconds is None:
            uptime_seconds = info.get("system", {}).get("uptime")
            
        if uptime_seconds is None:
            return None
            
        try:
            uptime_seconds = float(uptime_seconds)
        except (ValueError, TypeError):
            return None
            
        # Calculate boot time relative to current UTC time
        boot_time = dt_util.utcnow() - timedelta(seconds=uptime_seconds)
        return boot_time
