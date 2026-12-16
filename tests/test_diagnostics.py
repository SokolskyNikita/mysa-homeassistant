"""What a model report's diagnostics keep, and what they still hide."""

from datetime import datetime, timedelta
import json
from typing import Any

from aiohomekit.testing import FakeController
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from mysa_client.homekit import Field, LocalAction, LocalMode

from custom_components.mysa_local.const import DOMAIN
from custom_components.mysa_local.diagnostics import async_get_config_entry_diagnostics
from custom_components.mysa_local.event_history import redact_snapshot

from .common import DEVICE_ID, HKID, UNREACHABLE_ISSUE, hub_entry
from .conftest import setup_entry
from .harness import ClientSessionGenerator, async_fire_time_changed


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


async def test_repair_issue_names_keep_the_device_id_out_of_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    controller: FakeController,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Home Assistant copies issue IDs into the download, so they carry no MAC."""
    registry = ir.async_get(hass)
    # Names from 0.9.3 and earlier: one for this thermostat, and one for a
    # thermostat removed since.
    for old in (f"local_unreachable_{DEVICE_ID}", "cloud_only_0011223344ff"):
        ir.async_create_issue(
            hass,
            DOMAIN,
            old,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="local_unreachable",
            translation_placeholders={"name": "x", "host": "x", "minutes": "1"},
        )
    entry = hub_entry(signed_in=False, cloud_enabled=False)
    await setup_entry(hass, entry)
    assert [name for domain, name in registry.issues if domain == DOMAIN] == []

    controller.aliases[HKID].available = False
    thermostat = next(iter(entry.runtime_data.thermostats.values()))
    await thermostat.local.async_poll()
    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    names = [name for domain, name in registry.issues if domain == DOMAIN]
    assert names == [UNREACHABLE_ISSUE]

    assert await async_setup_component(hass, "diagnostics", {})
    client = await hass_client()
    response = await client.get(f"/api/diagnostics/config_entry/{entry.entry_id}")
    download = await response.json()
    assert [issue["issue_id"] for issue in download["issues"]] == [UNREACHABLE_ISSUE]
    assert DEVICE_ID not in json.dumps(download)
