"""Polling Mysa's cloud for every thermostat on the account."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
import time
from typing import TYPE_CHECKING, Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import update_coordinator
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from mysa_client.cloud import (
    AcFan,
    ButtonLock,
    Capabilities,
    DeviceRecord,
    DeviceState,
    FirmwareInfo,
    HeaterType,
    Mode,
    MysaAuthError,
    MysaClient,
    MysaConnectionError,
    MysaError,
    MysaNotFoundError,
    MysaRateLimitError,
    Setpoint,
    Swing,
    TemperatureOffset,
)
from mysa_client.cloud.commands import (
    CloudCommand,
    button_lock_changes,
    display_brightness_changes,
    fan_speed_changes,
    heater_type_settings,
    mode_changes,
    setpoint_limit_changes,
    settings_command,
    state_command,
    swing_changes,
    temperature_changes,
    temperature_offset_changes,
)
from mysa_client.cloud.const import (
    EXPERIMENTAL_CLOUD_FAMILIES,
    ModelFamily,
    model_family,
)
from mysa_client.cloud.device_commands import display_unit_command
from mysa_client.cloud.observations import MEASUREMENT_MAX_AGE, observe
from mysa_client.cloud.reconciliation import (
    PendingCommand,
    PendingCommandTracker,
    observation_issue_reason,
    pending_command,
    reconcile,
)
from mysa_client.cloud.setpoints import SetpointError
from mysa_client.cloud.validation import validate_cloud_command
from mysa_client.runtime.errors import error_category, is_outcome_unknown

from .const import (
    CLOUD_CAPABILITIES_INTERVAL,
    CLOUD_FALLBACK_INTERVAL,
    CLOUD_FIRMWARE_INTERVAL,
    CLOUD_HOLD_INTERVAL,
    CLOUD_LIVE_MODE_RENEW,
    CLOUD_LIVE_MODE_TIMEOUT,
    CLOUD_MAX_BACKOFF,
    CLOUD_RECORDS_INTERVAL,
    CLOUD_REFRESH_AFTER_WRITE,
    CLOUD_USAGE_INTERVAL,
    CLOUD_WRITE_SPACING,
    DOMAIN,
    LOGGER,
)
from .event_history import EventHistory
from .temperature import setpoint_error

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry


@dataclass(slots=True)
class CloudData:
    """Everything the cloud knows about the thermostats we care about."""

    states: dict[str, DeviceState] = field(default_factory=dict)
    records: dict[str, DeviceRecord] = field(default_factory=dict)
    capabilities: dict[str, Capabilities] = field(default_factory=dict)
    firmware: dict[str, FirmwareInfo] = field(default_factory=dict)
    usage_today: dict[str, tuple[datetime, float]] = field(default_factory=dict)
    holds: dict[str, dict[str, Any] | None] = field(default_factory=dict)
    # (reading_time, power_time) of the structured state each thermostat's
    # health values (free heap, voltage, ...) came from. Reconciliation
    # carries those values from its structured base without a clock of
    # their own, so these clocks decide whether they are current.
    health_clocks: dict[str, tuple[datetime | None, datetime | None]] = field(
        default_factory=dict
    )


def _health_clock(state: DeviceState) -> tuple[datetime | None, datetime | None]:
    return state.reading_time, state.power_time


# Home Assistant 2026.12 added this; earlier versions get the plain failure.
UpdateFailedUnreachable: type[UpdateFailed] = getattr(
    update_coordinator, "UpdateFailedUnreachable", UpdateFailed
)


def translated_error(key: str, **placeholders: str) -> HomeAssistantError:
    """A HomeAssistantError with a translated message."""
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders or None,
    )


class MysaCloudCoordinator(DataUpdateCoordinator[CloudData]):
    """Polls /state/batch for all thermostats, plus slower-moving extras."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: MysaClient,
        *,
        device_ids: Iterable[str],
        scan_interval: int,
        usage_device_ids: Iterable[str] = (),
        device_models: Mapping[str, str | None] | None = None,
        live_mode: bool = False,
        history: EventHistory | None = None,
    ) -> None:
        """Create the coordinator; nothing is fetched until the first refresh."""
        self._base_interval = timedelta(seconds=scan_interval)
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} cloud",
            update_interval=self._base_interval,
        )
        self.history = history if history is not None else EventHistory()
        self.client = client
        self.client.event_callback = self.history.request_event
        self.device_ids: set[str] = set(device_ids)
        self.device_models = dict(device_models or {})
        self.usage_device_ids: set[str] = set(usage_device_ids)
        self.live_mode = live_mode
        self._refresh_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()
        self._last_write = 0.0
        self._due: dict[str, float] = {}
        self.source_health: dict[str, dict[str, Any]] = {}
        self.command_tracker = PendingCommandTracker()
        # Kept as a compatibility view for entity-level dependent commands and
        # diagnostics that inspect a live pending operation.
        self.pending = self.command_tracker.pending
        self._optional_failures: dict[str, int] = {}
        self.live_devices: set[str] = set()
        self.live_sessions: dict[str, tuple[datetime, datetime | None, datetime]] = {}
        self._refresh_after_write: CALLBACK_TYPE | None = None
        self._confirmation_generation = 0
        # Thermostats whose LAN path is down while the cloud stands in.
        self.fallback: set[str] = set()

    # ---- polling -------------------------------------------------------

    def _is_due(self, what: str) -> bool:
        return time.monotonic() >= self._due.get(what, 0.0)

    def _mark_done(self, what: str, interval: timedelta) -> None:
        self._due[what] = time.monotonic() + interval.total_seconds()

    @callback
    def mark_stale(self, what: str) -> None:
        """Make the next refresh re-read `what` (records, holds, firmware...)."""
        self._due.pop(what, None)

    def _normal_interval(self) -> timedelta:
        if self.fallback and self.live_mode:
            return CLOUD_FALLBACK_INTERVAL
        return self._base_interval

    def _backoff(self) -> None:
        current = self.update_interval or self._normal_interval()
        self.update_interval = min(current * 2, CLOUD_MAX_BACKOFF)
        self.history.record(
            "backoff",
            noisy=True,
            source="cloud",
            delay_seconds=self.update_interval.total_seconds(),
        )

    @callback
    def set_fallback(self, device_id: str, active: bool) -> None:
        """Track whether a thermostat currently relies on the cloud.

        With the live mode option on, its home gets live mode and the poll
        speeds up while any does; both stop as soon as every LAN path is back.
        """
        if active == (device_id in self.fallback) or device_id not in self.device_ids:
            return
        if active:
            self.fallback.add(device_id)
        else:
            self.fallback.discard(device_id)
            homes = self._fallback_homes(self.data.records if self.data else {})
            for key in [k for k in self._due if k.startswith("live:")]:
                if key.removeprefix("live:") not in homes:
                    self._due.pop(key)
        self.history.record(
            "fallback",
            noisy=True,
            device_id=device_id,
            transport="cloud",
            active=active,
            delay_seconds=self._normal_interval().total_seconds(),
        )
        self.update_interval = self._normal_interval()
        if active:
            with self.history.detached():
                self.hass.async_create_task(self.async_request_refresh())

    def _fallback_homes(self, records: Mapping[str, DeviceRecord]) -> set[str]:
        homes = set()
        for dev in self.fallback:
            record = records.get(dev)
            if (
                record is not None
                and record.home_id
                and model_family(record.model) not in EXPERIMENTAL_CLOUD_FAMILIES
            ):
                homes.add(record.home_id)
        return homes

    async def _async_update_data(self) -> CloudData:
        async with self._refresh_lock:
            try:
                data = await self._async_fetch()
            except MysaAuthError as err:
                raise ConfigEntryAuthFailed(
                    translation_domain=DOMAIN, translation_key="auth_expired"
                ) from err
            except MysaRateLimitError as err:
                self._backoff()
                raise UpdateFailed(
                    translation_domain=DOMAIN,
                    translation_key="cloud_rate_limited",
                    retry_after=err.retry_after,
                ) from err
            except MysaError as err:
                self._backoff()
                # Mysa's servers being out of reach is not a fault here: Home
                # Assistant 2026.12 and later log it at info, not error.
                failed = (
                    UpdateFailedUnreachable
                    if isinstance(err, MysaConnectionError)
                    else UpdateFailed
                )
                raise failed(
                    translation_domain=DOMAIN,
                    translation_key="cloud_unavailable",
                    translation_placeholders={"error": error_category(err)},
                ) from err
            self.update_interval = self._normal_interval()
            return data

    async def _async_fetch(self) -> CloudData:
        old = self.data or CloudData()
        data = replace(
            old,
            states=dict(old.states),
            records=dict(old.records),
            capabilities=dict(old.capabilities),
            firmware=dict(old.firmware),
            usage_today=dict(old.usage_today),
            holds=dict(old.holds),
            health_clocks=dict(old.health_clocks),
        )
        ids = sorted(self.device_ids)

        if self._is_due("records"):
            try:
                records = await self.client.get_devices()
                data.records = records
                self._mark_done("records", CLOUD_RECORDS_INTERVAL)
                if self._optional_failures.pop("records", None):
                    self.history.record(
                        "source", noisy=True, source="records", status="recovery"
                    )
            except MysaAuthError:
                raise
            except MysaError as err:
                self._optional_backoff("records", err)

        for home in self._fallback_homes(data.records) if self.live_mode else ():
            if self._is_due(f"live:{home}"):
                await self._best_effort(self._start_live_mode, data, home)

        legacy_ids = [
            dev
            for dev in ids
            if model_family(
                data.records[dev].model
                if dev in data.records
                else self.device_models.get(dev)
            )
            not in EXPERIMENTAL_CLOUD_FAMILIES
        ]
        requests = {"S": self.client.get_states(ids)}
        if legacy_ids:
            requests["legacy"] = self.client.get_legacy_states(legacy_ids)
        results = await asyncio.gather(*requests.values(), return_exceptions=True)
        now = dt_util.utcnow()
        successful = []
        failures = []
        structured: dict[str, DeviceState] = {}
        for source, result in zip(requests, results, strict=True):
            previous_health = self.source_health.get(source)
            if isinstance(result, MysaAuthError):
                raise result
            if isinstance(result, BaseException):
                if not isinstance(result, MysaError):
                    raise result
                self.source_health[source] = {
                    "success": False,
                    "error": type(result).__name__,
                    "fetched_at": now.isoformat(),
                }
                if previous_health is None or previous_health.get("success"):
                    self.history.record(
                        "source",
                        noisy=True,
                        source=source,
                        status="failure",
                        error=error_category(result),
                    )
                failures.append(result)
            else:
                self.source_health[source] = {
                    "success": True,
                    "fetched_at": now.isoformat(),
                    "partial_errors": dict(self.client.source_errors.get(source, {})),
                    "route": self.client.legacy_source if source == "legacy" else "S",
                }
                partial = self.client.source_errors.get(source, {})
                if (
                    previous_health
                    and (
                        not previous_health.get("success")
                        or previous_health.get("partial_errors")
                    )
                    and not partial
                ):
                    self.history.record(
                        "source", noisy=True, source=source, status="recovery"
                    )
                for dev in partial:
                    self.history.record(
                        "source",
                        noisy=True,
                        device_id=dev,
                        source=source,
                        status="failure",
                        reason="unusable",
                    )
                successful.append(result)
                if source == "S":
                    structured = result
        if not successful:
            self._reconcile_pending(data, now)
            raise failures[0]
        for dev in ids:
            self._record_observation_issues(
                dev, [r[dev] for r in successful if dev in r], now
            )
            if dev in structured:
                data.health_clocks[dev] = _health_clock(structured[dev])
            data.states[dev] = reconcile(
                dev,
                [r[dev] for r in successful if dev in r],
                data.records.get(dev),
                old.states.get(dev),
                now,
            )
        for dev, (requested, baseline, expires) in self.live_sessions.items():
            state = data.states.get(dev)
            if (
                now <= expires
                and state
                and state.reading_time
                and state.reading_time >= requested
                and (baseline is None or state.reading_time > baseline)
            ):
                self.live_devices.add(dev)
            elif now > expires:
                self.live_devices.discard(dev)
        self._reconcile_pending(data, now)

        # The slower data is best effort: a failure keeps the previous values.
        for dev in ids:
            if dev not in data.records and dev not in data.states:
                continue
            if self._is_due(f"caps:{dev}"):
                await self._best_effort(self._fetch_capabilities, data, dev)
            if dev not in legacy_ids:
                continue
            if self._is_due(f"firmware:{dev}"):
                await self._best_effort(self._fetch_firmware, data, dev)
            if self._is_due(f"hold:{dev}"):
                await self._best_effort(self._fetch_hold, data, dev)
            if dev in self.usage_device_ids and self._is_due(f"usage:{dev}"):
                await self._best_effort(self._fetch_usage, data, dev)
        return data

    async def _best_effort(self, fetch: Any, data: CloudData, dev: str) -> None:
        prefix = {
            "_fetch_capabilities": "caps",
            "_fetch_firmware": "firmware",
            "_fetch_hold": "hold",
            "_fetch_usage": "usage",
            "_start_live_mode": "live",
        }[fetch.__name__]
        key = f"{prefix}:{dev}"
        try:
            await fetch(data, dev)
        except MysaAuthError:
            raise
        except MysaError as err:
            self._optional_backoff(key, err)

        else:
            if self._optional_failures.pop(key, None):
                self.history.record(
                    "source",
                    noisy=True,
                    device_id=dev if prefix != "live" else None,
                    source=prefix,
                    status="recovery",
                )

    def _optional_backoff(self, key: str, err: MysaError) -> None:
        failures = self._optional_failures.get(key, 0) + 1
        self._optional_failures[key] = failures
        seconds = min(3600, 30 * 2 ** min(failures, 7))
        if isinstance(err, MysaRateLimitError) and err.retry_after:
            seconds = max(seconds, err.retry_after)
        if isinstance(err, MysaNotFoundError):
            seconds = 86400
        self._mark_done(key, timedelta(seconds=seconds))
        source, _, dev = key.partition(":")
        self.history.record(
            "backoff",
            noisy=True,
            device_id=dev if source != "live" else None,
            source=source,
            error=error_category(err),
            delay_seconds=seconds,
        )

    async def _start_live_mode(self, data: CloudData, home: str) -> None:
        streamed = await self.client.start_live_mode(home, CLOUD_LIVE_MODE_TIMEOUT)
        self.history.record("source", noisy=True, source="live", status="accepted")
        now = dt_util.utcnow()
        for dev in streamed:
            state = data.states.get(dev)
            baseline = state.reading_time if state else None
            self.live_sessions[dev] = (
                now,
                baseline,
                now + timedelta(seconds=CLOUD_LIVE_MODE_TIMEOUT),
            )
        expected = {
            dev
            for dev in self.fallback
            if dev in data.records and data.records[dev].home_id == home
        }
        if not expected.issubset(streamed):
            raise MysaConnectionError(
                "Live reporting was not accepted for every requested device"
            )
        self._mark_done(f"live:{home}", CLOUD_LIVE_MODE_RENEW)

    async def _fetch_capabilities(self, data: CloudData, dev: str) -> None:
        data.capabilities[dev] = await self.client.get_capabilities(dev)
        self._mark_done(f"caps:{dev}", CLOUD_CAPABILITIES_INTERVAL)

    async def _fetch_firmware(self, data: CloudData, dev: str) -> None:
        data.firmware[dev] = await self.client.get_firmware_info(dev)
        self._mark_done(f"firmware:{dev}", CLOUD_FIRMWARE_INTERVAL)

    async def _fetch_hold(self, data: CloudData, dev: str) -> None:
        data.holds[dev] = await self.client.get_hold(dev)
        self._mark_done(f"hold:{dev}", CLOUD_HOLD_INTERVAL)

    async def _fetch_usage(self, data: CloudData, dev: str) -> None:
        record = data.records.get(dev)
        zone_name = record.time_zone if record else None
        # async_get_time_zone loads the zone off the event loop. If Home
        # Assistant can't load the thermostat's zone, the day starts in Home
        # Assistant's zone but Mysa is still sent the thermostat's zone name.
        tz = (
            await dt_util.async_get_time_zone(zone_name) if zone_name else None
        ) or dt_util.get_default_time_zone()
        usage = await self.client.get_usage_today(
            dev, tz, time_zone_name=zone_name, now=dt_util.utcnow()
        )
        data.usage_today[dev] = (usage.start, usage.heat_seconds)
        self._mark_done(f"usage:{dev}", CLOUD_USAGE_INTERVAL)

    # ---- reads and writes used by entities ------------------------------

    def device_family(self, device_id: str) -> ModelFamily | None:
        """Use saved model identity when the account list is unavailable."""
        record, state = self.record(device_id), self.state(device_id)
        return model_family(
            (record.model if record else None)
            or self.device_models.get(device_id)
            or (state.model if state else None)
        )

    def state(self, device_id: str) -> DeviceState | None:
        """Latest state of one thermostat, if the cloud has it."""
        return self.data.states.get(device_id) if self.data else None

    def command_value(self, device_id: str, name: str, fallback: Any) -> Any:
        """Use current intent for dependent writes, never for entity readings."""
        return self.command_tracker.command_value(
            device_id, name, fallback, dt_util.utcnow()
        )

    def measurement_max_age(self, device_id: str) -> timedelta:
        """Tighten freshness only after telemetry proves live reporting started."""
        session = self.live_sessions.get(device_id)
        if (
            device_id in self.live_devices
            and session
            and dt_util.utcnow() <= session[2]
        ):
            return max(
                timedelta(seconds=90), (self.update_interval or self._base_interval) * 3
            )
        return MEASUREMENT_MAX_AGE

    def measurement_fresh(self, device_id: str, name: str) -> bool:
        """Check this field's own clock, independent of the room-temperature clock."""
        state = self.state(device_id)
        obs = state.observations.get(name) if state else None
        return bool(
            obs and obs.fresh(dt_util.utcnow(), self.measurement_max_age(device_id))
        )

    def health_fresh(self, device_id: str, *, power: bool = False) -> bool:
        """Whether the structured state's health values are current.

        Free heap, core temperature, voltage and maximum current have no
        observation of their own; they are fresh while the reading of the
        structured state they came from is. With ``power`` (voltage, which
        comes from the power section first), a power-section clock must be
        fresh too: that section can stay unchanged for a day.
        """
        clocks = self.data.health_clocks.get(device_id) if self.data else None
        if clocks is None:
            return False
        reading, power_time = clocks
        now, max_age = dt_util.utcnow(), self.measurement_max_age(device_id)

        def fresh(clock: datetime | None) -> bool:
            return observe(None, "S", clock.timestamp() if clock else None, now).fresh(
                now, max_age
            )

        return fresh(reading) and (not power or power_time is None or fresh(power_time))

    def record(self, device_id: str) -> DeviceRecord | None:
        """Settings record of one thermostat."""
        return self.data.records.get(device_id) if self.data else None

    def capabilities(self, device_id: str) -> Capabilities | None:
        """Capability document of one thermostat."""
        return self.data.capabilities.get(device_id) if self.data else None

    async def async_fetch_state(self, device_id: str) -> DeviceState:
        """Read one thermostat's state right now (used to verify writes)."""
        state = await self.client.get_state(device_id)
        if self.data is not None:
            self._record_observation_issues(device_id, [state], dt_util.utcnow())
            self.data.health_clocks[device_id] = _health_clock(state)
            state = reconcile(
                device_id,
                [state],
                self.data.records.get(device_id),
                self.data.states.get(device_id),
                dt_util.utcnow(),
            )
            self.data.states[device_id] = state
            self._reconcile_pending(self.data, dt_util.utcnow())
            self.async_update_listeners()
        return state

    async def _async_spaced(self, call: Callable[[], Awaitable[Any]]) -> None:
        async with self._write_lock:
            await self._async_spaced_locked(call)

    async def _async_spaced_locked(self, call: Callable[[], Awaitable[Any]]) -> None:
        """Space one request while the caller owns ``_write_lock``."""
        wait = self._last_write + CLOUD_WRITE_SPACING - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            await call()
        except MysaAuthError as err:
            self.config_entry.async_start_reauth(self.hass)
            raise translated_error("auth_expired") from err
        except MysaNotFoundError as err:
            raise translated_error(
                "cloud_write_failed", error=error_category(err)
            ) from err
        except MysaConnectionError as err:
            raise translated_error(
                "cloud_unavailable", error=error_category(err)
            ) from err
        except MysaError as err:
            raise translated_error(
                "cloud_write_failed", error=error_category(err)
            ) from err
        finally:
            self._last_write = time.monotonic()
        self._schedule_refresh_after_write()

    @callback
    def _schedule_refresh_after_write(
        self, attempt: int = 0, generation: int | None = None
    ) -> None:
        """Bounded readbacks accommodate reports arriving after the first read."""
        if generation is None:
            self._confirmation_generation += 1
            generation = self._confirmation_generation
        if self._refresh_after_write is not None:
            self._refresh_after_write()

        async def _readback() -> None:
            await self.async_refresh()
            if (
                generation == self._confirmation_generation
                and self.last_update_success
                and attempt < 2
                and any(
                    command.status in ("pending", "ambiguous", "stored")
                    and dt_util.utcnow() < command.expires_at
                    for commands in self.pending.values()
                    for command in commands.values()
                )
            ):
                self._schedule_refresh_after_write(attempt + 1, generation)

        @callback
        def _refresh(_now: datetime) -> None:
            # Not the debounced request_refresh: its cooldown would delay the
            # confirmation of back-to-back writes by up to 10 s.
            self._refresh_after_write = None
            self.config_entry.async_create_background_task(
                self.hass, _readback(), f"{DOMAIN} refresh after write"
            )

        for dev, commands in self.pending.items():
            seen: set[str] = set()
            for command in commands.values():
                if command.correlation_id in seen or command.status not in {
                    "pending",
                    "ambiguous",
                    "stored",
                }:
                    continue
                seen.add(command.correlation_id)
                self.history.record(
                    "retry",
                    device_id=dev,
                    command_id=command.correlation_id,
                    operation="readback",
                    attempt=attempt + 1,
                    delay_seconds=CLOUD_REFRESH_AFTER_WRITE
                    if attempt == 0
                    else 5 * attempt,
                )
        with self.history.detached():
            self._refresh_after_write = async_call_later(
                self.hass,
                CLOUD_REFRESH_AFTER_WRITE if attempt == 0 else 5 * attempt,
                _refresh,
            )

    async def async_update_state(
        self, device_id: str, changes: Mapping[str, Mapping[str, Any]]
    ) -> None:
        """Write state sections through the cloud."""
        payload = {section: dict(fields) for section, fields in changes.items()}
        await self.async_execute(device_id, state_command(payload))

    def _record_observation_issues(
        self, dev: str, states: list[DeviceState], now: datetime
    ) -> None:
        """Explain rejected clocks and stale/mismatching command readbacks."""
        for state in states:
            for name, obs in state.observations.items():
                command = self.pending.get(dev, {}).get(name)
                reason = observation_issue_reason(name, obs, command, now)
                if reason:
                    self.history.record(
                        "observation",
                        noisy=True,
                        device_id=dev,
                        command_id=command.correlation_id if command else None,
                        field=name,
                        source=obs.source,
                        reason=reason,
                        observations={name: obs},
                    )

    def _command_event(
        self, dev: str, command: PendingCommand, status: str, **fields: Any
    ) -> None:
        self.history.record(
            "command",
            device_id=dev,
            command_id=command.correlation_id,
            operation="set_settings" if command.stored_fields else "set_state",
            status=status,
            transport="cloud",
            **fields,
        )

    def _reconcile_pending(self, data: CloudData, now: datetime) -> None:
        for (
            dev,
            command,
            _before_status,
            _before_confirmation,
        ) in self.command_tracker.reconcile(data.states, data.records, now):
            self._command_event(
                dev,
                command,
                command.status,
                observations=command.evidence,
                evidence="device_report"
                if command.status == "confirmed"
                else "configuration_storage"
                if command.status == "stored"
                else "none",
            )

    def _validate_command(self, device_id: str, command: CloudCommand) -> None:
        """Validate a client-encoded command against current device facts."""
        state = self.state(device_id)
        family = self.device_family(device_id)
        caps = self.capabilities(device_id)
        try:
            validate_cloud_command(
                family,
                caps,
                state,
                command.expected,
                lambda name, fallback: self.command_value(device_id, name, fallback),
                command_kind=command.kind,
            )
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err

    async def _tracked_write(
        self,
        device_id: str,
        call: Callable[[], Awaitable[Any]],
        command_spec: CloudCommand,
    ) -> None:
        """Serialize validation, supersession and execution for every command."""
        async with self._write_lock:
            await self._tracked_write_locked(device_id, call, command_spec)

    async def _tracked_write_locked(
        self,
        device_id: str,
        call: Callable[[], Awaitable[Any]],
        command_spec: CloudCommand,
    ) -> None:
        command = pending_command(
            command_spec.expected,
            self.state(device_id),
            dt_util.utcnow(),
            command_spec.stored_fields,
        )
        command.correlation_id = self.history.command_id()
        self._command_event(
            device_id,
            command,
            "submitted",
            requested=command_spec.expected or command_spec.payload,
            baseline={
                key: value
                for key, value in command.baseline.items()
                if key in command_spec.expected
            },
        )
        try:
            self._validate_command(device_id, command_spec)
        except HomeAssistantError:
            self._command_event(device_id, command, "failed", error="validation_failed")
            raise
        for prior in self.command_tracker.track(device_id, command):
            if prior.correlation_id != command.correlation_id:
                self._command_event(
                    device_id,
                    prior,
                    "superseded",
                    superseded_by=command.correlation_id,
                )
        try:
            with self.history.command(command.correlation_id, device_id):
                await self._async_spaced_locked(call)
            self._command_event(device_id, command, "accepted", evidence="none")
            if command.status == "unchanged":
                self._command_event(device_id, command, "unchanged", evidence="none")
        except asyncio.CancelledError:
            if command.status != "superseded":
                command.status = "ambiguous"
            self._command_event(device_id, command, "ambiguous", error="cancelled")
            raise
        except HomeAssistantError as err:
            if command.status != "superseded":
                command.status = (
                    "ambiguous" if is_outcome_unknown(err.__cause__) else "failed"
                )
            self._command_event(
                device_id,
                command,
                command.status,
                error=error_category(err.__cause__ or err),
            )
            self._schedule_refresh_after_write()
            raise
        finally:
            if command_spec.stored_fields:
                self.mark_stale("records")
            self.async_update_listeners()

    async def async_execute(self, device_id: str, command: CloudCommand) -> None:
        """Validate, send, track, and reconcile one typed cloud write."""

        async def call() -> None:
            try:
                await self.client.execute_command(
                    device_id,
                    command,
                    family=self.device_family(device_id),
                    capabilities=self.capabilities(device_id),
                    state=self.state(device_id),
                    command_value=lambda name, fallback: self.command_value(
                        device_id, name, fallback
                    ),
                )
            except ValueError as err:
                raise HomeAssistantError(str(err)) from err

        await self._tracked_write(device_id, call, command)

    async def async_set_temperature(
        self,
        device_id: str,
        mode: Mode | None,
        temperature: Setpoint,
        *,
        family: ModelFamily | None = None,
    ) -> None:
        """Set a temperature target using the cloud protocol's mode mapping.

        ``family`` (default: ``device_family``) decides what a single target
        in heat/cool means: a Mini-Split AC writes ``targetAuto.setpoint``;
        any other model refuses it, as a translated validation error.
        """
        try:
            changes = temperature_changes(
                mode,
                temperature,
                family=family if family is not None else self.device_family(device_id),
            )
        except SetpointError as err:
            raise setpoint_error(err, "C") from err
        await self.async_execute(device_id, state_command(changes))

    async def async_set_mode(self, device_id: str, mode: Mode) -> None:
        """Set operating mode through the cloud."""
        await self.async_execute(device_id, state_command(mode_changes(mode)))

    async def async_set_fan_speed(
        self, device_id: str, speed: AcFan, mode: Mode | None = None
    ) -> None:
        """Set an AC fan speed through the cloud."""
        await self.async_execute(
            device_id, state_command(fan_speed_changes(speed, mode))
        )

    async def async_set_swing(
        self, device_id: str, direction: str, value: Swing
    ) -> None:
        """Set an AC swing direction through the cloud."""
        await self.async_execute(
            device_id, state_command(swing_changes(direction, value))
        )

    async def async_set_display_brightness(
        self, device_id: str, *, active: int, idle: int
    ) -> None:
        """Set both display brightness values through the cloud."""
        await self.async_execute(
            device_id,
            state_command(display_brightness_changes(active, idle)),
        )

    async def async_set_button_lock(self, device_id: str, value: ButtonLock) -> None:
        """Lock or unlock the thermostat's physical buttons through the cloud."""
        await self.async_execute(device_id, state_command(button_lock_changes(value)))

    async def async_set_setpoint_limit(
        self, device_id: str, value: Setpoint, *, minimum: bool
    ) -> None:
        """Set a heating setpoint bound through the cloud."""
        await self.async_execute(
            device_id,
            state_command(setpoint_limit_changes(value, minimum=minimum)),
        )

    async def async_set_temperature_offset(
        self, device_id: str, value: TemperatureOffset
    ) -> None:
        """Set the thermostat's room-temperature correction."""
        await self.async_execute(
            device_id, state_command(temperature_offset_changes(value))
        )

    async def async_update_settings(
        self, device_id: str, fields: Mapping[str, Any]
    ) -> None:
        """Write settings-record fields through the cloud."""
        await self.async_execute(device_id, settings_command(dict(fields)))

    async def async_set_display_unit(self, device_id: str, unit: str) -> None:
        """Set the thermostat's display unit through the cloud."""
        await self.async_execute(
            device_id, display_unit_command(unit, self.device_family(device_id))
        )

    async def async_set_heater_type(
        self, device_id: str, heater_type: int | HeaterType
    ) -> None:
        """Set the heater profile through the cloud."""
        await self.async_execute(
            device_id, settings_command(heater_type_settings(heater_type))
        )

    async def async_call(
        self,
        call: Callable[[], Awaitable[Any]],
        *,
        stale: Iterable[str] = (),
        device_id: str | None = None,
        operation: str = "other_write",
        requested: Mapping[str, Any] | None = None,
    ) -> None:
        """Run any other cloud write (holds, schedules, firmware) the same way."""
        with self.history.command(self.history.command_id(), device_id):
            self.history.record(
                "command",
                operation=operation,
                transport="cloud",
                status="submitted",
                requested=requested or {},
            )
            try:
                await self._async_spaced(call)
            except asyncio.CancelledError:
                self.history.record(
                    "command",
                    operation=operation,
                    transport="cloud",
                    status="ambiguous",
                    error="cancelled",
                )
                raise
            except HomeAssistantError as err:
                cause = err.__cause__ or err
                self.history.record(
                    "command",
                    operation=operation,
                    transport="cloud",
                    status="ambiguous" if is_outcome_unknown(cause) else "failed",
                    error=error_category(cause),
                )
                raise
            else:
                self.history.record(
                    "command",
                    operation=operation,
                    transport="cloud",
                    status="accepted",
                    evidence="none",
                )
        for what in stale:
            self.mark_stale(what)

    async def async_shutdown(self) -> None:
        """Cancel the pending after-write refresh."""
        self._confirmation_generation += 1
        if self._refresh_after_write is not None:
            self._refresh_after_write()
            self._refresh_after_write = None
        self.client.event_callback = None
        await super().async_shutdown()
