"""Moving a thermostat over from HomeKit Device: errors, and the way on."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from unittest.mock import AsyncMock, patch

from aiohomekit.testing import FakeController
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from mysa_client.homekit import (
    AccessoryInfo,
    HomeKitAuthenticationError,
    HomeKitConnectionError,
    HomeKitError,
    HomeKitMaxPeersError,
)
import pytest

from custom_components.mysa_local.const import (
    CONF_MIGRATE_FROM,
    CONF_PAIRING,
    DOMAIN,
    SUBENTRY_THERMOSTAT,
)
from custom_components.mysa_local.pairing_store import (
    PairingStore,
    async_load_pending_pairings,
    pairing_store,
)

from .common import DEVICE_ID, HKID, PAIRING_DATA, discovery, hub_entry
from .harness import MockConfigEntry

# Flows leave entry reloads running; finish them before patches are undone.
pytestmark = pytest.mark.usefixtures("drain_background_tasks")

COPY_PAIRING = "custom_components.mysa_local.flows.thermostat.async_copy_pairing"


def homekit_device_entry(
    hass: HomeAssistant, *, hkid: str = HKID, title: str = "Mysa-d4e5f6"
) -> MockConfigEntry:
    """A Mysa that HomeKit Device has set up: its entry and its device."""
    entry = MockConfigEntry(
        domain="homekit_controller",
        title=title,
        data={**PAIRING_DATA, "AccessoryPairingID": hkid},
        unique_id=hkid.lower(),
    )
    entry.add_to_hass(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("homekit_controller", hkid)},
        manufacturer="Empowered Homes Inc.",
        model="BB-V2-0-L",
        name=title,
    )
    return entry


def copy_pairing(*errors: Exception) -> AsyncMock:
    """Stand in for adding our key through the other pairing.

    Fails with each error in turn, then succeeds the way the real call does:
    it hands the new keys over to be saved and returns them.
    """
    remaining = list(errors)

    async def _copy(
        hass: HomeAssistant,
        source: Mapping[str, Any],
        *,
        on_pairing_saved: Callable[[Mapping[str, Any]], Awaitable[None]],
    ) -> tuple[dict[str, Any], AccessoryInfo]:
        if remaining:
            raise remaining.pop(0)
        await on_pairing_saved(PAIRING_DATA)
        info = AccessoryInfo(name="Mysa-d4e5f6", model="BB-V2-0-L", mac=DEVICE_ID)
        return dict(PAIRING_DATA), info

    return AsyncMock(side_effect=_copy)


async def start_takeover(hass: HomeAssistant) -> dict[str, Any]:
    """Open setup and choose to move a thermostat over."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert "takeover" in result["menu_options"]
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "takeover"}
    )


@pytest.mark.parametrize(
    ("error", "key"),
    [
        pytest.param(HomeKitMaxPeersError("full"), "max_peers", id="max_peers"),
        pytest.param(
            HomeKitAuthenticationError("rejected"), "takeover_failed", id="rejected"
        ),
        pytest.param(
            HomeKitConnectionError("asleep"), "cannot_connect_device", id="unreachable"
        ),
        pytest.param(HomeKitError("odd answer"), "takeover_failed", id="other"),
    ],
)
async def test_takeover_error_then_retry(
    hass: HomeAssistant, error: Exception, key: str
) -> None:
    """A thermostat that refuses our key keeps the page open for another try."""
    hkc = homekit_device_entry(hass)
    result = await start_takeover(hass)
    assert result["step_id"] == "takeover_confirm"
    assert result["description_placeholders"]["name"] == "Mysa-d4e5f6"

    with patch(COPY_PAIRING, copy_pairing(error)):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "takeover_confirm"
        assert result["errors"] == {"base": key}
        assert await async_load_pending_pairings(hass) == {}
        # HomeKit Device still has the thermostat.
        assert hass.config_entries.async_get_entry(hkc.entry_id) is not None

        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "cloud_offer"
    saved = (await async_load_pending_pairings(hass))[HKID.lower()]
    assert saved["pairing"] == PAIRING_DATA
    assert saved["migrate_from"] == hkc.entry_id


async def test_takeover_that_cannot_be_saved_then_retry(hass: HomeAssistant) -> None:
    """If the new keys can't be stored, nothing moves and the page stays open."""
    hkc = homekit_device_entry(hass)
    result = await start_takeover(hass)

    with patch(COPY_PAIRING, copy_pairing()):
        with patch.object(
            PairingStore, "async_save", AsyncMock(side_effect=OSError("disk full"))
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {}
            )
        assert result["step_id"] == "takeover_confirm"
        assert result["errors"] == {"base": "takeover_failed"}
        assert await async_load_pending_pairings(hass) == {}

        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "cloud_offer"
    saved = (await async_load_pending_pairings(hass))[HKID.lower()]
    assert saved["migrate_from"] == hkc.entry_id


async def test_takeover_resumes_keys_saved_earlier(
    hass: HomeAssistant, controller: FakeController
) -> None:
    """Keys added in an earlier, interrupted takeover are used, not added again."""
    hkc = homekit_device_entry(hass)
    await pairing_store(hass).async_save(
        HKID.lower(),
        PAIRING_DATA,
        name="Mysa-d4e5f6",
        model=None,
        migrate_from=hkc.entry_id,
    )
    result = await start_takeover(hass)

    with patch(COPY_PAIRING, copy_pairing()) as copy:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "cloud_offer"
    copy.assert_not_awaited()
    saved = (await async_load_pending_pairings(hass))[HKID.lower()]
    assert saved["migrate_from"] == hkc.entry_id


async def test_takeover_asks_which_thermostat(hass: HomeAssistant) -> None:
    """With several thermostats in HomeKit Device, the user picks one."""
    first = homekit_device_entry(hass)
    second = homekit_device_entry(hass, hkid="11:11:11:11:11:11", title="Mysa-aaaaaa")
    result = await start_takeover(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "takeover"
    selector = next(iter(result["data_schema"].schema.values()))
    assert {o["value"]: o["label"] for o in selector.config["options"]} == {
        first.entry_id: "Mysa-d4e5f6",
        second.entry_id: "Mysa-aaaaaa",
    }

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"entry": second.entry_id}
    )
    assert result["step_id"] == "takeover_confirm"
    assert result["description_placeholders"]["name"] == "Mysa-aaaaaa"


async def test_takeover_when_the_thermostat_left_homekit_device(
    hass: HomeAssistant,
) -> None:
    """A thermostat removed from HomeKit Device meanwhile ends the flow."""
    hkc = homekit_device_entry(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert "takeover" in result["menu_options"]

    dev_reg = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(dev_reg, hkc.entry_id):
        dev_reg.async_remove_device(device.id)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "takeover"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_homekit_device_entries"


async def test_takeover_when_the_entry_was_deleted_before_confirming(
    hass: HomeAssistant,
) -> None:
    """Deleting the HomeKit Device entry while the page is open ends the flow."""
    hkc = homekit_device_entry(hass)
    result = await start_takeover(hass)
    assert result["step_id"] == "takeover_confirm"

    # Stands in for HomeKit Device's own cleanup (it unpairs its controller).
    with patch.object(hkc, "async_remove", AsyncMock()):
        await hass.config_entries.async_remove(hkc.entry_id)
    with patch(COPY_PAIRING, copy_pairing()) as copy:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_homekit_device_entries"
    copy.assert_not_awaited()


async def test_discovery_of_thermostat_in_homekit_device_offers_takeover(
    hass: HomeAssistant,
) -> None:
    """A paired Mysa that HomeKit Device has goes straight to the takeover page."""
    hkc = homekit_device_entry(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_HOMEKIT},
        data=discovery(paired=True),
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "takeover_confirm"

    with patch(COPY_PAIRING, copy_pairing(HomeKitConnectionError("asleep"))):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        assert result["errors"] == {"base": "cannot_connect_device"}
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "cloud_offer"
    saved = (await async_load_pending_pairings(hass))[HKID.lower()]
    assert saved["migrate_from"] == hkc.entry_id


async def test_takeover_into_an_existing_entry(hass: HomeAssistant) -> None:
    """Add thermostat offers the takeover too, and records where it came from."""
    hkc = homekit_device_entry(hass)
    entry = hub_entry(signed_in=False, subentries=[])
    entry.add_to_hass(hass)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_THERMOSTAT),
        context={"source": config_entries.SOURCE_USER},
    )
    assert result["menu_options"] == ["pick", "takeover", "wifi_help"]
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "takeover"}
    )
    assert result["step_id"] == "takeover_confirm"

    with patch(COPY_PAIRING, copy_pairing(HomeKitMaxPeersError("full"))):
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], {}
        )
        assert result["errors"] == {"base": "max_peers"}
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], {}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (subentry,) = entry.subentries.values()
    assert subentry.unique_id == DEVICE_ID
    assert subentry.data[CONF_PAIRING] == PAIRING_DATA
    assert subentry.data[CONF_MIGRATE_FROM] == hkc.entry_id
