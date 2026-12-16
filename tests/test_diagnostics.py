"""What a model report's diagnostics keep, and what they still hide."""

from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant
from mysa_client.homekit import Field, LocalAction, LocalMode

from custom_components.mysa_local.diagnostics import async_get_config_entry_diagnostics
from custom_components.mysa_local.event_history import redact_snapshot

from .common import hub_entry
from .conftest import setup_entry


def test_homekit_snapshot_keeps_fields_actions_and_read_health() -> None:
    """Every HomeKit field, action and mode survives; error text does not."""
    snapshot = {
        "model": "BB-V2-0",
        "recovery": {
            "refresh_pending": True,
            "last_refresh_error": "Accessory at 192.0.2.20 did not answer",
            "missing_fields": [Field.CURRENT_ACTION.value],
        },
        "fields": {
            field.value: {
                "value": LocalAction.IDLE.value,
                "valid_values": [action.value for action in LocalAction],
            }
            for field in Field
        },
        "modes": [mode.value for mode in LocalMode],
    }
    safe = redact_snapshot(snapshot)
    assert set(safe["fields"]) == {field.value for field in Field}
    assert safe["fields"]["current_action"] == snapshot["fields"]["current_action"]
    assert safe["modes"] == snapshot["modes"]
    assert safe["recovery"] == {
        "refresh_pending": True,
        "last_refresh_error": "**REDACTED**",
        "missing_fields": ["current_action"],
    }


async def test_local_diagnostics_show_action_health_and_age(
    hass: HomeAssistant, controller: Any
) -> None:
    """A locally paired thermostat's file says what it is doing and how old it is."""
    entry = hub_entry(signed_in=False, cloud_enabled=False)
    await setup_entry(hass, entry)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    homekit = diagnostics["thermostats"][0]["homekit"]
    action = homekit["fields"]["current_action"]
    assert action["value"] in {a.value for a in LocalAction}
    assert set(action["valid_values"]) <= {a.value for a in LocalAction}
    assert homekit["recovery"]["missing_fields"] == []
    created = datetime.fromisoformat(diagnostics["entry_created_at"])
    assert created <= datetime.fromisoformat(diagnostics["generated_at"])
