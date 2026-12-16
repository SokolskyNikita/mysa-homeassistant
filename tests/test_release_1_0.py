"""Behaviour added for 1.0: reported models, schedule limits, runtime, logging."""

from datetime import UTC, datetime, time, timedelta
import logging
from typing import Any

from aiohomekit.testing import FakeController
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from mysa_client.cloud import (
    OWNER_REPORTED_MODELS,
    TESTED_MODELS,
    Mode,
    ModelFamily,
    SetpointRules,
    schedule_event_limit,
)
import pytest

from custom_components.mysa_local.flows.shared import needs_untested_notice
from custom_components.mysa_local.schedule import build_events
from custom_components.mysa_local.thermostat import RuntimeTracker

from .common import HKID, hub_entry
from .conftest import setup_entry


def test_only_unreported_models_get_the_untested_notice() -> None:
    """A tested or owner-reported model goes straight through setup."""
    for model in TESTED_MODELS | OWNER_REPORTED_MODELS:
        assert not needs_untested_notice(model)
    assert {"BB-V2-0-L", "BB-V2-0", "INF-V1-0"} <= TESTED_MODELS | OWNER_REPORTED_MODELS
    for model in ("BB-V1-1", "AC-V1-0", "BB-V2-1", None):
        assert needs_untested_notice(model)


def _events(count: int) -> list[dict[str, Any]]:
    """`count` schedule events, eight a day at most, each on one day."""
    days = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    return [
        {"days": [days[n % 7]], "time": time(n // 7, 0), "temperature": 20}
        for n in range(count)
    ]


def test_schedule_over_the_models_event_limit_is_refused_clearly() -> None:
    """The limit is the model's own, and the error says how many is too many."""
    limit = schedule_event_limit(ModelFamily.BASEBOARD_V2)
    assert limit < schedule_event_limit(ModelFamily.BASEBOARD_LITE)
    rules = SetpointRules()
    assert len(build_events(_events(limit), Mode.HEAT, rules=rules, max_events=limit))
    with pytest.raises(ServiceValidationError) as refused:
        build_events(_events(limit + 1), Mode.HEAT, rules=rules, max_events=limit)
    assert refused.value.translation_key == "schedule_too_many_events"
    assert refused.value.translation_placeholders == {
        "count": str(limit + 1),
        "limit": str(limit),
    }


def test_schedule_with_two_events_in_one_slot_is_refused_clearly() -> None:
    """A schedule mysa-client refuses reaches the user as a validation error."""
    twice = [
        {"days": ["mon"], "time": time(7, 0), "temperature": 20},
        {"days": ["mon"], "time": time(7, 0), "temperature": 21},
    ]
    with pytest.raises(ServiceValidationError) as refused:
        build_events(twice, Mode.HEAT, rules=SetpointRules())
    assert refused.value.translation_key == "schedule_refused"


async def test_runtime_counts_real_time_when_the_clocks_go_back(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Two hours of heating across the autumn change is two hours, not one."""
    await hass.config.async_set_time_zone("America/Toronto")
    # 01:30 EDT on 2026-11-01; the clocks go back from 02:00 EDT to 01:00 EST.
    freezer.move_to(datetime(2026, 11, 1, 5, 30, tzinfo=UTC))
    tracker = RuntimeTracker()
    tracker.update(True)
    freezer.tick(timedelta(hours=2))  # 02:30 EST, one hour later on the clock
    assert tracker.total() == pytest.approx(7200)
    tracker.update(False)
    assert tracker.total() == pytest.approx(7200)


async def test_runtime_still_restarts_at_local_midnight(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """A cycle running past midnight counts from midnight for the new day."""
    await hass.config.async_set_time_zone("America/Toronto")
    freezer.move_to(datetime(2026, 12, 15, 4, 30, tzinfo=UTC))  # 23:30 EST
    tracker = RuntimeTracker()
    tracker.update(True)
    freezer.tick(timedelta(hours=1))  # 00:30 the next day
    assert tracker.total() == pytest.approx(1800)


async def test_losing_and_regaining_a_thermostat_is_logged_once_each(
    hass: HomeAssistant,
    controller: FakeController,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Going offline and coming back are each one info line naming the thermostat."""
    entry = hub_entry(signed_in=False, cloud_enabled=False)
    with caplog.at_level(logging.INFO, logger="custom_components.mysa_local"):
        await setup_entry(hass, entry)
        local = next(iter(entry.runtime_data.thermostats.values())).local

        def lines() -> list[str]:
            return [
                record.getMessage()
                for record in caplog.records
                if record.levelno == logging.INFO
                and "local network" in record.getMessage()
            ]

        assert lines() == []  # the first connection after start-up is not news
        controller.aliases[HKID].available = False
        await local.async_poll()
        await local.async_poll()
        lost = "Living Room can't be reached on the local network"
        assert lines() == [f"{lost} (HomeKit connection lost)"]
        controller.aliases[HKID].available = True
        await local.async_poll()
        assert lines()[1:] == ["Living Room is reachable on the local network again"]


async def test_runtime_counts_real_time_when_the_clocks_go_forward(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """One hour of heating across the spring change is one hour, not two."""
    await hass.config.async_set_time_zone("America/Toronto")
    # 01:30 EST on 2027-03-14; the clocks go forward from 02:00 EST to 03:00 EDT.
    freezer.move_to(datetime(2027, 3, 14, 6, 30, tzinfo=UTC))
    tracker = RuntimeTracker()
    tracker.update(True)
    freezer.tick(timedelta(hours=1))  # 03:30 EDT, two hours later on the clock
    assert tracker.total() == pytest.approx(3600)
