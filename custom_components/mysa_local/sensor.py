"""Sensors: climate and light readings, connection diagnostics, runtime, power and energy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorExtraStoredData,
    SensorStateClass,
)
from homeassistant.const import (
    LIGHT_LUX,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfInformation,
    UnitOfPower,
    UnitOfRatio,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.restore_state import ExtraStoredData

from .account import ACCOUNT_OFF, ACCOUNT_ON, can_pair_locally
from .const import CONNECTION_CLOUD, CONNECTION_LOCAL, CONNECTION_OFFLINE
from .data import MysaConfigEntry
from .entity import MysaCloudEntity, MysaEntity, async_add_when_ready
from .thermostat import Thermostat

PARALLEL_UPDATES = 0
RUNTIME_REFRESH = timedelta(minutes=1)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MysaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of every thermostat."""

    def _entities(thermostat: Thermostat) -> list[MysaEntity]:
        entities: list[MysaEntity] = [
            TemperatureSensor(thermostat),
            ConnectionPathSensor(thermostat),
        ]
        if can_pair_locally(thermostat.model) or thermostat.has_local:
            entities.append(HomeKitPairingSensor(thermostat))
        if not thermostat.basic_cloud_only:
            entities.append(HeatingRuntimeSensor(thermostat))
        if thermostat.cloud is not None:
            entities.append(MysaAccountSensor(thermostat))
        if thermostat.heater_watts > 0 and not thermostat.basic_cloud_only:
            entities.append(HeaterPowerSensor(thermostat))
            entities.append(EnergySensor(thermostat))
        state = thermostat.cloud_state
        if (
            (state is not None and state.humidity is not None)
            or (thermostat.capabilities and thermostat.capabilities.humidity_sensor)
            or thermostat.has_mqtt_value("humidity")
        ):
            entities.append(HumiditySensor(thermostat))
        if thermostat.is_heating_model and (
            (state is not None and state.duty_cycle is not None)
            or thermostat.has_mqtt_value("duty_cycle")
        ):
            entities.append(HeatingDutyCycleSensor(thermostat))
        if state is not None and state.rssi is not None:
            entities.append(WifiSignalSensor(thermostat))
        if thermostat.has_light_sensor:
            entities.append(IlluminanceSensor(thermostat))
        if state is not None:
            entities.extend(
                HealthSensor(thermostat, description)
                for description in HEALTH_SENSORS
                if getattr(state, description.field) is not None
            )
        return entities

    async_add_when_ready(entry, async_add_entities, _entities)


class TemperatureSensor(MysaEntity, SensorEntity):
    """Room temperature, for history and statistics."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def __init__(self, thermostat: Thermostat) -> None:
        """Create the entity."""
        super().__init__(thermostat, "temperature")

    @property
    def native_value(self) -> float | None:
        """Room temperature in °C."""
        return self.thermostat.current_temperature


class HumiditySensor(MysaEntity, SensorEntity):
    """Room humidity, preferring a fresh MQTT report over cloud telemetry.

    Created whenever the cloud reports a value, whatever the capability data
    says: the Baseboard Lite's capabilities claim no humidity sensor, yet it
    reports a temperature-compensated reading that matched a separate sensor in
    the same room (dew point within 1 °C, 2026-10-11).
    """

    _attr_device_class = SensorDeviceClass.HUMIDITY
    _attr_native_unit_of_measurement = UnitOfRatio.PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(self, thermostat: Thermostat) -> None:
        """Create the entity."""
        super().__init__(thermostat, "humidity")

    @property
    def available(self) -> bool:
        """MQTT is independent of REST; cloud fallback needs a healthy poll."""
        source = self.thermostat.humidity_source
        return source == "mqtt" or (
            source == "cloud" and self.thermostat.cloud_connected
        )

    @property
    def native_value(self) -> float | None:
        """Relative humidity in %."""
        return self.thermostat.humidity

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Identify which live source supplied the reading."""
        return {"source": self.thermostat.humidity_source}


class IlluminanceSensor(MysaEntity, SensorEntity):
    """Ambient light from the HomeKit Light Sensor service.

    Created only when the local pairing advertises that service, reported on
    the in-floor INF-V1-0 (mysa-client#29). Neither cloud API reports light
    level, so the entity is unavailable while HomeKit is down.
    """

    _attr_device_class = SensorDeviceClass.ILLUMINANCE
    _attr_native_unit_of_measurement = LIGHT_LUX
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(self, thermostat: Thermostat) -> None:
        """Create the entity."""
        super().__init__(thermostat, "illuminance")

    @property
    def available(self) -> bool:
        """Available while HomeKit has a current reading."""
        return self.thermostat.illuminance is not None

    @property
    def native_value(self) -> float | None:
        """Light level in lx."""
        return self.thermostat.illuminance


class HeatingDutyCycleSensor(MysaEntity, SensorEntity):
    """Numeric heater duty cycle, as a percentage of the interval."""

    _attr_native_unit_of_measurement = UnitOfRatio.PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1
    _attr_translation_key = "heating_duty_cycle"

    def __init__(self, thermostat: Thermostat) -> None:
        """Create the entity."""
        super().__init__(thermostat, "heating_duty_cycle")

    @property
    def available(self) -> bool:
        """MQTT readings are independent of REST; cloud needs a healthy poll."""
        source = self.thermostat.duty_cycle_source
        return source == "mqtt" or (
            source == "cloud" and self.thermostat.cloud_connected
        )

    @property
    def native_value(self) -> float | None:
        """Convert the device's 0..1 fraction to a percentage."""
        fraction = self.thermostat.duty_cycle
        return round(fraction * 100, 1) if fraction is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Identify which live source supplied the reading."""
        return {"source": self.thermostat.duty_cycle_source}


class ConnectionPathSensor(MysaEntity, SensorEntity):
    """Which path is serving the thermostat: local, cloud or offline."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_options = [CONNECTION_LOCAL, CONNECTION_CLOUD, CONNECTION_OFFLINE]
    _attr_translation_key = "connection_path"

    def __init__(self, thermostat: Thermostat) -> None:
        """Create the entity."""
        super().__init__(thermostat, "connection_path")

    @property
    def available(self) -> bool:
        """Always available: 'offline' is a valid answer."""
        return True

    @property
    def native_value(self) -> str:
        """local, cloud or offline."""
        return self.thermostat.connection_path

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Why the local path is down, if it is."""
        local = self.thermostat.local
        if local is None:
            return (
                {"support": "experimental_cloud"}
                if self.thermostat.basic_cloud_only
                else {"homekit": "not paired"}
            )
        attrs: dict[str, Any] = {"homekit_host": local.host}
        if not local.available and local.last_error:
            attrs["homekit_error"] = local.last_error
        return attrs


class HomeKitPairingSensor(MysaEntity, SensorEntity):
    """Whether the thermostat is paired locally, or reached only via the cloud."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_options = ["paired", "not_paired"]
    _attr_translation_key = "homekit_pairing"

    def __init__(self, thermostat: Thermostat) -> None:
        """Create the entity."""
        super().__init__(thermostat, "homekit_pairing")

    @property
    def available(self) -> bool:
        """Always known."""
        return True

    @property
    def native_value(self) -> str:
        """Paired or not_paired."""
        return "paired" if self.thermostat.has_local else "not_paired"


class MysaAccountSensor(MysaEntity, SensorEntity):
    """Whether the thermostat is on the signed-in Mysa account."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_options = [ACCOUNT_ON, ACCOUNT_OFF]
    _attr_translation_key = "mysa_account"

    def __init__(self, thermostat: Thermostat) -> None:
        """Create the entity."""
        super().__init__(thermostat, "mysa_account")

    @property
    def available(self) -> bool:
        """Available while the cloud's thermostat list is known."""
        return self.thermostat.account_status is not None

    @property
    def native_value(self) -> str | None:
        """on_account or not_on_account."""
        return self.thermostat.account_status


class WifiSignalSensor(MysaCloudEntity, SensorEntity):
    """Wi-Fi signal as the thermostat reports it to the cloud."""

    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_translation_key = "wifi_signal"

    def __init__(self, thermostat: Thermostat) -> None:
        """Create the entity."""
        super().__init__(thermostat, "wifi_signal")

    @property
    def available(self) -> bool:
        """Only expose RSSI while its telemetry reading is fresh."""
        cloud = self.thermostat.cloud
        return bool(
            self.thermostat.cloud_connected
            and cloud
            and cloud.measurement_fresh(self.thermostat.device_id, "rssi")
        )

    @property
    def native_value(self) -> int | None:
        """RSSI in dBm."""
        state = self.cloud_state
        return state.rssi if state else None


@dataclass(frozen=True, kw_only=True)
class HealthSensorDescription(SensorEntityDescription):
    """A device-health value from the structured cloud state."""

    #: The DeviceState attribute that holds the value.
    field: str
    #: Whether the value comes from the power section first (its own clock).
    power: bool = False


# Only fields whose unit and meaning were confirmed on real hardware
# (mysa-client 0.4.0's "Device health and electrical fields").
HEALTH_SENSORS: tuple[HealthSensorDescription, ...] = (
    HealthSensorDescription(
        key="core_temperature",
        field="core_temperature",
        translation_key="core_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
    ),
    HealthSensorDescription(
        key="free_memory",
        field="free_heap",
        translation_key="free_memory",
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_display_precision=0,
    ),
    HealthSensorDescription(
        key="line_voltage",
        field="voltage",
        power=True,
        translation_key="line_voltage",
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        suggested_display_precision=0,
    ),
    # The highest load current the thermostat has seen, not the present draw.
    HealthSensorDescription(
        key="max_load_current",
        field="max_current",
        translation_key="max_load_current",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        suggested_display_precision=1,
    ),
)


class HealthSensor(MysaCloudEntity, SensorEntity):
    """A diagnostic value only the structured cloud state reports.

    Created when the cloud state reports the value, disabled by default, and
    available only while the reading it came from is fresh.
    """

    entity_description: HealthSensorDescription
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(
        self, thermostat: Thermostat, description: HealthSensorDescription
    ) -> None:
        """Create the entity."""
        super().__init__(thermostat, description.key, description)

    @property
    def available(self) -> bool:
        """Only while the structured reading that carried the value is fresh."""
        cloud = self.thermostat.cloud
        return bool(
            self.thermostat.cloud_connected
            and cloud
            and cloud.health_fresh(
                self.thermostat.device_id, power=self.entity_description.power
            )
            and self.native_value is not None
        )

    @property
    def native_value(self) -> float | None:
        """The value as the cloud reports it."""
        state = self.cloud_state
        value = getattr(state, self.entity_description.field) if state else None
        return float(value) if value is not None else None


class RuntimeExtraData(ExtraStoredData):
    """Local runtime count saved across restarts."""

    def __init__(self, day: date, seconds: float) -> None:
        """Store the day and the locally counted seconds."""
        self.day = day
        self.seconds = seconds

    def as_dict(self) -> dict[str, Any]:
        """Serialize."""
        return {"day": self.day.isoformat(), "seconds": self.seconds}


class _EveryMinute(MysaEntity):
    """Writes its state once a minute, not on every thermostat update.

    Runtime and energy move with every update while heating (several a
    minute), and statistics only need them once a minute.
    """

    async def async_added_to_hass(self) -> None:
        """Start the minute timer."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_interval(self.hass, self._refresh, RUNTIME_REFRESH)
        )

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """The timer doesn't depend on the entity ID (see MysaEntity)."""
        super().async_entity_id_changed(old_entity_id)

    @callback
    def _handle_update(self) -> None:
        """Nothing to do: the minute timer writes the state."""

    @callback
    def _refresh(self, _now: datetime) -> None:
        self.async_write_ha_state()


class HeatingRuntimeSensor(_EveryMinute, RestoreSensor):
    """Hours of heating since local midnight; resets daily."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_suggested_display_precision = 2
    _attr_translation_key = "heating_runtime_today"

    def __init__(self, thermostat: Thermostat) -> None:
        """Create the entity."""
        super().__init__(thermostat, "heating_runtime_today")

    @property
    def available(self) -> bool:
        """The local count is always meaningful, even while offline."""
        return True

    async def async_added_to_hass(self) -> None:
        """Restore today's local count."""
        await super().async_added_to_hass()
        if (stored := await self.async_get_last_extra_data()) is not None:
            data = stored.as_dict()
            try:
                day = date.fromisoformat(str(data.get("day")))
                seconds = float(data.get("seconds", 0))
            except TypeError, ValueError:
                pass
            else:
                self.thermostat.runtime.restore(day, seconds)

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """The restored count doesn't depend on the entity ID (see MysaEntity)."""
        super().async_entity_id_changed(old_entity_id)

    @property
    def extra_restore_state_data(self) -> SensorExtraStoredData | RuntimeExtraData:  # type: ignore[override]
        """Save the local count, not just the displayed value."""
        tracker = self.thermostat.runtime
        return RuntimeExtraData(tracker.day, tracker.total())

    @property
    def native_value(self) -> float:
        """Hours today."""
        return round(self.thermostat.runtime_today / 3600, 4)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Where the number comes from."""
        return {"source": self.thermostat.runtime_source}


class HeaterPowerSensor(MysaEntity, SensorEntity):
    """Heater power now: the wattage set for this thermostat while it heats."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0
    _attr_translation_key = "heater_power"

    def __init__(self, thermostat: Thermostat) -> None:
        """Create the entity."""
        super().__init__(thermostat, "heater_power")

    @property
    def native_value(self) -> float | None:
        """W: relay load locally, or average load over the cloud reading interval."""
        fraction = self.thermostat.heat_fraction
        return self.thermostat.heater_watts * fraction if fraction is not None else None


class EnergySensor(_EveryMinute, SensorEntity):
    """Heater energy today: runtime x the wattage set for this thermostat."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_suggested_display_precision = 3
    _attr_translation_key = "energy_today"

    def __init__(self, thermostat: Thermostat) -> None:
        """Create the entity."""
        super().__init__(thermostat, "energy_today")

    @property
    def available(self) -> bool:
        """Derived from the runtime, so always available."""
        return True

    @property
    def native_value(self) -> float:
        """KWh today."""
        hours = self.thermostat.runtime_today / 3600
        return round(hours * self.thermostat.heater_watts / 1000, 4)
