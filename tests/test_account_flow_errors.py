"""Mysa account steps of the thermostat and options flows: errors and odd cases."""

from __future__ import annotations

from typing import Any

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest

from custom_components.mysa_local.const import (
    CONF_CLOUD_ENABLED,
    CONF_MODEL,
    CONF_PAIRING,
    SUBENTRY_THERMOSTAT,
)

from .common import (
    DEVICE_ID,
    HOME_ID,
    FakeCloud,
    cloud_only_subentry,
    hub_entry,
    thermostat_subentry,
)
from .conftest import setup_entry
from .harness import MockConfigEntry

# Flows leave entry reloads running; finish them before patches are undone.
pytestmark = pytest.mark.usefixtures("drain_background_tasks", "controller")

ACCOUNT_SENSOR = "sensor.living_room_mysa_account"


async def thermostat_menu(
    hass: HomeAssistant, entry: MockConfigEntry
) -> dict[str, Any]:
    """Open the page of the entry's only thermostat."""
    (subentry,) = entry.subentries.values()
    return await entry.start_subentry_reconfigure_flow(hass, subentry.subentry_id)


async def choose(
    hass: HomeAssistant, result: dict[str, Any], step: str
) -> dict[str, Any]:
    """Pick a menu option in a thermostat flow."""
    return await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": step}
    )


async def submit(
    hass: HomeAssistant, result: dict[str, Any], data: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Submit a form in a thermostat flow."""
    return await hass.config_entries.subentries.async_configure(
        result["flow_id"], data or {}
    )


async def refresh_account(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Have the integration read the account's thermostat list again."""
    cloud = entry.runtime_data.cloud
    cloud.mark_stale("records")
    await cloud.async_refresh()
    await hass.async_block_till_done()


# ---- adding to the account --------------------------------------------------


async def test_account_step_cannot_load_homes_then_retry(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """Without the list of homes nothing is claimed; a retry reads it again."""
    cloud.remove_from_account()
    entry = hub_entry()
    await setup_entry(hass, entry)
    result = await thermostat_menu(hass, entry)

    cloud.bootstrap_status = 503
    result = await choose(hass, result, "account_add")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "account"
    assert result["errors"] == {"base": "cannot_connect"}
    result = await submit(hass, result)
    assert result["errors"] == {"base": "cannot_connect"}
    assert cloud.claims == []

    cloud.bootstrap_status = None
    result = await submit(hass, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "added_to_account"
    assert [claim["Id"] for claim in cloud.claims] == [DEVICE_ID]
    assert hass.states.get(ACCOUNT_SENSOR).state == "on_account"


async def test_account_step_claim_not_found_then_retry(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """An answer that is neither a refusal nor an outage is a failed claim."""
    cloud.remove_from_account()
    entry = hub_entry()
    await setup_entry(hass, entry)
    result = await thermostat_menu(hass, entry)
    result = await choose(hass, result, "account_add")

    cloud.claim_status = 404
    result = await submit(hass, result)
    assert result["step_id"] == "account"
    assert result["errors"] == {"base": "claim_failed"}
    assert hass.states.get(ACCOUNT_SENSOR).state == "not_on_account"

    cloud.claim_status = None
    result = await submit(hass, result)
    assert result["reason"] == "added_to_account"
    assert hass.states.get(ACCOUNT_SENSOR).state == "on_account"


async def test_account_step_asks_which_home(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """An account with two homes must say where the thermostat goes."""
    cabin = "00000000-0000-4000-8000-0000000000a2"
    cloud.remove_from_account()
    cloud.bootstrap["data"]["homes"].append({"Id": cabin, "Name": "Cabin", "Zones": []})
    cloud.bootstrap["data"]["user"]["AllowedHomes"].append(cabin)
    entry = hub_entry()
    await setup_entry(hass, entry)
    result = await thermostat_menu(hass, entry)

    result = await choose(hass, result, "account_add")
    assert result["step_id"] == "account"
    assert not result["errors"]
    selector = result["data_schema"].schema["home"]
    assert {o["value"]: o["label"] for o in selector.config["options"]} == {
        HOME_ID: "DefaultHome",
        cabin: "Cabin",
    }

    result = await submit(hass, result, {"home": cabin})
    assert result["reason"] == "added_to_account"
    assert [claim["Home"] for claim in cloud.claims] == [cabin]


async def turn_cloud_off(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Turn the Mysa cloud off in the options, as from another browser tab."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_CLOUD_ENABLED: False}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.runtime_data.cloud is None


@pytest.mark.xfail(
    strict=True,
    reason="With the cloud turned off meanwhile, the account step claims "
    "nothing but still ends with added_to_account",
)
async def test_account_add_after_the_cloud_was_turned_off(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """Add to account can't work without the cloud, and mustn't report success."""
    cloud.remove_from_account()
    entry = hub_entry()
    await setup_entry(hass, entry)
    result = await thermostat_menu(hass, entry)
    assert "account_add" in result["menu_options"]

    await turn_cloud_off(hass, entry)
    result = await choose(hass, result, "account_add")
    assert cloud.claims == []
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] != "added_to_account"


# ---- removing from the account, and names -----------------------------------


async def test_account_remove_error_then_retry(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """A removal Mysa didn't answer keeps the page open; the retry removes it."""
    entry = hub_entry()
    await setup_entry(hass, entry)
    result = await thermostat_menu(hass, entry)
    result = await choose(hass, result, "account_remove")
    assert result["step_id"] == "account_remove"

    cloud.backend_status = 503
    result = await submit(hass, result)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "account_remove"
    assert result["errors"] == {"base": "cannot_connect"}
    assert hass.states.get(ACCOUNT_SENSOR).state == "on_account"

    cloud.backend_status = None
    result = await submit(hass, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "removed_from_account"
    assert not cloud.on_account
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(ACCOUNT_SENSOR).state == "not_on_account"


async def named_differently(hass: HomeAssistant) -> MockConfigEntry:
    """Set up a thermostat called one thing here and another in the Mysa app."""
    sub = thermostat_subentry()
    sub["title"] = "Mysa-d4e5f6"
    entry = hub_entry(subentries=[sub])
    await setup_entry(hass, entry)
    return entry


async def test_rename_in_mysa_error_then_retry(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """A rename Mysa didn't take keeps the page open; the retry renames it."""
    entry = await named_differently(hass)
    result = await thermostat_menu(hass, entry)
    result = await choose(hass, result, "name_to_mysa")
    assert result["step_id"] == "name_to_mysa"

    cloud.backend_status = 503
    result = await submit(hass, result)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "name_to_mysa"
    assert result["errors"] == {"base": "cannot_connect"}
    assert result["description_placeholders"]["cloud_name"] == "Living Room"

    cloud.backend_status = None
    result = await submit(hass, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "renamed_in_mysa"
    assert cloud.devices["DevicesObj"][DEVICE_ID]["Name"] == "Mysa-d4e5f6"


@pytest.mark.parametrize("step", ["name_from_mysa", "name_to_mysa"])
async def test_rename_when_the_thermostat_left_the_account(
    hass: HomeAssistant, cloud: FakeCloud, step: str
) -> None:
    """With its Mysa name gone meanwhile, there is nothing to rename."""
    entry = await named_differently(hass)
    result = await thermostat_menu(hass, entry)
    assert step in result["menu_options"]

    cloud.remove_from_account()
    await refresh_account(hass, entry)
    result = await choose(hass, result, step)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cloud_unavailable"
    assert cloud.settings == []
    (subentry,) = entry.subentries.values()
    assert subentry.title == "Mysa-d4e5f6"


# ---- adding from the account ------------------------------------------------


async def test_add_from_account_when_nothing_is_left_to_add(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """A thermostat that left the account while the menu was open can't be picked."""
    entry = hub_entry(subentries=[])
    await setup_entry(hass, entry)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_THERMOSTAT),
        context={"source": config_entries.SOURCE_USER},
    )
    assert "cloud_pick" in result["menu_options"]

    cloud.remove_from_account()
    await refresh_account(hass, entry)
    result = await choose(hass, result, "cloud_pick")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_cloud_devices"
    assert entry.subentries == {}


async def test_add_cloud_only_model_from_account_shows_untested_notice(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """A model without HomeKit skips the pairing offer and gets the notice."""
    device_id = cloud.add_unsupported()
    entry = hub_entry()
    await setup_entry(hass, entry)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_THERMOSTAT),
        context={"source": config_entries.SOURCE_USER},
    )
    result = await choose(hass, result, "cloud_pick")
    assert result["step_id"] == "cloud_pick"

    result = await submit(hass, result, {"device": device_id})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert "BB-V3-0" in result["description_placeholders"]["model"]

    result = await submit(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Hallway"
    assert result["data"][CONF_MODEL] == "BB-V3-0"
    assert CONF_PAIRING not in result["data"]
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_pair_from_settings_not_found_then_skip(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """A cloud-only thermostat that isn't advertising stays cloud only on skip."""
    entry = hub_entry(subentries=[cloud_only_subentry()])
    await setup_entry(hass, entry)
    result = await thermostat_menu(hass, entry)
    assert "local_pair" in result["menu_options"]

    # The fixture's Lite is paired already, so it isn't offered for pairing.
    result = await choose(hass, result, "local_pair")
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "local_not_found"
    result = await choose(hass, result, "local_find")
    assert result["step_id"] == "local_not_found"

    result = await choose(hass, result, "local_skip")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "local_skipped"
    (subentry,) = entry.subentries.values()
    assert CONF_PAIRING not in subentry.data


# ---- the options' account page ----------------------------------------------


async def test_options_account_page_lists_thermostat_not_on_account(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """A thermostat that left the account is still listed, and marked."""
    cloud.remove_from_account()
    entry = hub_entry()
    await setup_entry(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert "turned off" not in result["description_placeholders"]["account"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "account"}
    )
    assert result["step_id"] == "account"
    assert result["description_placeholders"]["thermostats"].endswith(
        "| Living Room | — | Mysa Baseboard Lite | ⚠️ Not on the account |"
    )
    assert result["description_placeholders"]["add_hint"] == ""


async def test_options_say_when_the_cloud_is_off(hass: HomeAssistant) -> None:
    """Signed in with the cloud turned off: said so, and no account page."""
    entry = hub_entry(cloud_enabled=False)
    await setup_entry(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["menu_options"] == ["settings", "sign_out"]
    assert (
        "The Mysa cloud is turned off."
        in (result["description_placeholders"]["account"])
    )


async def test_options_account_page_after_the_cloud_was_turned_off(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """The account page has nothing to show once the cloud is off."""
    entry = hub_entry()
    await setup_entry(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert "account" in result["menu_options"]

    await turn_cloud_off(hass, entry)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "account"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cloud_unavailable"
