"""HomeKit discoveries that end at once, and what a later one still does."""

from __future__ import annotations

from dataclasses import replace

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
import pytest

from custom_components.mysa_local.const import CONF_PAIRING, DOMAIN

from .common import (
    DEVICE_ID,
    HKID,
    PAIRING_CODE,
    PAIRING_DATA,
    cloud_only_subentry,
    discovery,
    hub_entry,
)

# Flows leave entry reloads running; finish them before patches are undone.
pytestmark = pytest.mark.usefixtures("drain_background_tasks")


def without_model() -> ZeroconfServiceInfo:
    """An advertisement whose TXT record has no model."""
    info = discovery()
    return replace(
        info, properties={k: v for k, v in info.properties.items() if k != "md"}
    )


def without_id() -> ZeroconfServiceInfo:
    """An advertisement whose TXT record has no HomeKit ID."""
    info = discovery()
    return replace(
        info, properties={k: v for k, v in info.properties.items() if k != "id"}
    )


@pytest.mark.parametrize(
    "advertisement",
    [
        pytest.param(replace(discovery(), port=0), id="no_port"),
        pytest.param(discovery(host="169.254.10.20"), id="link_local_only"),
        pytest.param(without_model(), id="no_model"),
        pytest.param(without_id(), id="no_id"),
    ],
)
@pytest.mark.usefixtures("unpaired_controller")
async def test_invalid_discovery_aborts_and_a_valid_one_still_works(
    hass: HomeAssistant, advertisement: ZeroconfServiceInfo
) -> None:
    """An advertisement we can't use is dropped without blocking the next one."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_HOMEKIT}, data=advertisement
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "invalid_discovery"
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN) == []

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_HOMEKIT}, data=discovery()
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"pairing_code": PAIRING_CODE}
    )
    assert result["step_id"] == "cloud_offer"


@pytest.mark.usefixtures("unpaired_controller")
async def test_discovery_while_the_user_is_pairing_the_same_thermostat(
    hass: HomeAssistant,
) -> None:
    """A thermostat picked by hand isn't offered again by a discovery."""
    picked = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    picked = await hass.config_entries.flow.async_configure(
        picked["flow_id"], {"next_step_id": "pick"}
    )
    picked = await hass.config_entries.flow.async_configure(
        picked["flow_id"], {"device": HKID.lower()}
    )
    assert picked["step_id"] == "pair"

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_HOMEKIT}, data=discovery()
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_in_progress"

    # The flow the user is in is untouched.
    picked = await hass.config_entries.flow.async_configure(
        picked["flow_id"], {"pairing_code": PAIRING_CODE}
    )
    assert picked["step_id"] == "cloud_offer"


@pytest.mark.usefixtures("unpaired_controller")
async def test_repeated_discovery_keeps_one_flow(hass: HomeAssistant) -> None:
    """The same advertisement arriving again doesn't open a second flow."""
    first = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_HOMEKIT}, data=discovery()
    )
    assert first["step_id"] == "pair"

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_HOMEKIT}, data=discovery()
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_in_progress"
    assert len(hass.config_entries.flow.async_progress_by_handler(DOMAIN)) == 1

    first = await hass.config_entries.flow.async_configure(
        first["flow_id"], {"pairing_code": PAIRING_CODE}
    )
    assert first["step_id"] == "cloud_offer"


@pytest.mark.usefixtures("unpaired_controller")
async def test_discovery_pairs_a_thermostat_added_from_the_account(
    hass: HomeAssistant,
) -> None:
    """Pairing a discovered Lite that is already there, cloud only, upgrades it."""
    entry = hub_entry(signed_in=False, subentries=[cloud_only_subentry()])
    entry.add_to_hass(hass)
    (subentry,) = entry.subentries.values()
    assert CONF_PAIRING not in subentry.data

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_HOMEKIT}, data=discovery()
    )
    assert result["step_id"] == "pair"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"pairing_code": "999-99-998"}
    )
    assert result["errors"] == {"pairing_code": "wrong_code"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"pairing_code": PAIRING_CODE}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "thermostat_updated"
    (subentry,) = entry.subentries.values()
    assert subentry.unique_id == DEVICE_ID
    assert subentry.title == "Living Room"
    assert subentry.data[CONF_PAIRING] == PAIRING_DATA
