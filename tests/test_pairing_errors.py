"""Pairing error paths: each shows its error, then the flow carries on."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Generator, Sequence
from contextlib import contextmanager
from importlib.util import find_spec
from typing import Any
from unittest.mock import AsyncMock, patch

from aiohomekit import exceptions as hap
from aiohomekit.controller.abstract import FinishPairing
from aiohomekit.testing import FakeController, FakePairing
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.storage import Store
from mysa_client.homekit import HomeKitProtocol
import pytest

from custom_components.mysa_local.const import (
    CONF_PAIRING,
    DOMAIN,
    SUBENTRY_THERMOSTAT,
)
from custom_components.mysa_local.homekit_codes import (
    CONF_REMEMBER_HOMEKIT_CODE,
    homekit_codes,
)
from custom_components.mysa_local.pairing_store import (
    PENDING_PAIRINGS_STORAGE_KEY,
    PairingStore,
    async_load_pending_pairings,
    pairing_store,
)

from .common import (
    HKID,
    PAIRING_CODE,
    PAIRING_DATA,
    LiteDiscovery,
    discovery,
    hub_entry,
    lite_accessories,
    make_controller,
)

# Flows leave entry reloads running; finish them before patches are undone.
pytestmark = pytest.mark.usefixtures("drain_background_tasks")

RESUME_LABEL = "Resume Living Room (Mysa Baseboard Lite)"
# The harness for the minimum Home Assistant; tests/harness.py has the details.
OLD_HARNESS = find_spec("pytest_homeassistant") is None


@pytest.fixture(autouse=True)
def removed_store_is_forgotten(hass_storage: dict[str, Any]) -> Generator[None]:
    """Make a removed store load as empty under the older test harness too.

    The older harness's fake storage leaves a loaded store's data on the Store
    object and doesn't drop it on removal, so a flow that deleted the last
    saved pairing read it back and resumed it. Home Assistant and the newer
    harness forget a removed store; this makes the older one do the same.
    Delete it together with tests/harness.py.
    """
    if not OLD_HARNESS:
        yield
        return
    remove = Store.async_remove

    async def async_remove(store: Store[Any]) -> None:
        await remove(store)
        store._data = None

    with patch.object(Store, "async_remove", async_remove):
        yield


@contextmanager
def homekit(controller: FakeController) -> Generator[None]:
    """Serve this fake controller wherever the integration asks for HomeKit."""
    get = AsyncMock(return_value=HomeKitProtocol.from_controller(controller))
    with (
        patch("custom_components.mysa_local.async_get_controller", get),
        patch(
            "custom_components.mysa_local.flows.thermostat.async_get_controller", get
        ),
        patch("custom_components.mysa_local.homekit_adapter.async_get_controller", get),
    ):
        yield


@pytest.fixture
async def lite() -> AsyncGenerator[FakeController]:
    """A fake controller with one unpaired Lite on the network."""
    controller = await make_controller(paired=False, unpaired=True)
    with homekit(controller):
        yield controller


def fail_pair_setup(
    controller: FakeController,
    *,
    start: Sequence[Exception] = (),
    finish: Sequence[Exception] = (),
) -> None:
    """Make the fake Lite fail its next pair-setup starts or finishes.

    The errors are aiohomekit's own, raised where a real accessory's answer
    would raise them, so the client's translation runs too. Once they are used
    up the Lite pairs normally.
    """
    lite_discovery = controller.discoveries[HKID]
    real_start = lite_discovery.async_start_pairing
    start_errors, finish_errors = list(start), list(finish)

    async def async_start_pairing(alias: str) -> FinishPairing:
        if start_errors:
            raise start_errors.pop(0)
        real_finish = await real_start(alias)

        async def finish_pairing(code: str) -> Any:
            if finish_errors:
                raise finish_errors.pop(0)
            return await real_finish(code)

        return finish_pairing

    lite_discovery.async_start_pairing = async_start_pairing  # type: ignore[method-assign]


def reset_lite(controller: FakeController) -> None:
    """Factory-reset the paired Lite: our key is gone and it advertises unpaired."""
    controller.pairings.pop(HKID, None)
    controller.discoveries[HKID] = LiteDiscovery(controller, lite_accessories())


async def discovered(hass: HomeAssistant, *, paired: bool = False) -> dict[str, Any]:
    """Start the flow Home Assistant opens when a Lite advertises itself."""
    return await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_HOMEKIT},
        data=discovery(paired=paired),
    )


async def submit_code(
    hass: HomeAssistant, result: dict[str, Any], *, remember: bool = False
) -> dict[str, Any]:
    """Submit the pairing form with the Lite's code."""
    return await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"pairing_code": PAIRING_CODE, CONF_REMEMBER_HOMEKIT_CODE: remember},
    )


async def finish_local_only(
    hass: HomeAssistant, result: dict[str, Any]
) -> dict[str, Any]:
    """Skip the Mysa sign-in and create the entry."""
    assert result["step_id"] == "cloud_offer"
    with patch("custom_components.mysa_local.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "finish"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    return result


async def save_pending(hass: HomeAssistant) -> None:
    """Leave a pairing behind, as an interrupted setup does."""
    await pairing_store(hass).async_save(
        HKID.lower(), PAIRING_DATA, name="Living Room", model="BB-V2-0-L"
    )


def pick_options(result: dict[str, Any]) -> dict[str, str]:
    """The thermostats the pick form offers: value -> label."""
    selector = next(iter(result["data_schema"].schema.values()))
    return {option["value"]: option["label"] for option in selector.config["options"]}


# ---- starting pair-setup ----------------------------------------------------


@pytest.mark.parametrize(
    ("error", "key"),
    [
        pytest.param(hap.BusyError("M2"), "busy", id="busy"),
        pytest.param(hap.MaxTriesError("M2"), "max_tries", id="max_tries"),
        pytest.param(
            hap.AccessoryDisconnectedError("HAP server restarting"),
            "cannot_connect_device",
            id="disconnected",
        ),
        pytest.param(TimeoutError(), "cannot_connect_device", id="timeout"),
        pytest.param(hap.InvalidError("M2"), "pairing_failed", id="protocol_error"),
        pytest.param(IndexError("no address"), "pairing_failed", id="index_error"),
    ],
)
async def test_pair_setup_start_error_then_retry(
    hass: HomeAssistant, lite: FakeController, error: Exception, key: str
) -> None:
    """A Lite that won't start pair-setup keeps the form open for another try."""
    fail_pair_setup(lite, start=[error])
    result = await discovered(hass)
    assert result["step_id"] == "pair"

    result = await submit_code(hass, result)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair"
    assert result["errors"] == {"base": key}
    assert await async_load_pending_pairings(hass) == {}

    result = await submit_code(hass, result)
    result = await finish_local_only(hass, result)
    (subentry,) = result["result"].subentries.values()
    assert subentry.data[CONF_PAIRING] == PAIRING_DATA


async def test_pair_setup_when_thermostat_left_the_network(
    hass: HomeAssistant, lite: FakeController
) -> None:
    """A Lite that stopped advertising can be paired once it is back."""
    result = await discovered(hass)
    gone = lite.discoveries.pop(HKID)

    result = await submit_code(hass, result)
    assert result["step_id"] == "pair"
    assert result["errors"] == {"base": "cannot_connect_device"}

    lite.discoveries[HKID] = gone
    result = await submit_code(hass, result)
    assert result["step_id"] == "cloud_offer"


async def test_pair_setup_refused_as_already_paired(
    hass: HomeAssistant, lite: FakeController
) -> None:
    """A Lite paired elsewhere since it was discovered ends the flow."""
    fail_pair_setup(lite, start=[hap.UnavailableError("M2")])
    result = await discovered(hass)

    result = await submit_code(hass, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_paired"
    assert await async_load_pending_pairings(hass) == {}


async def test_picked_thermostat_busy_before_the_code_is_typed(
    hass: HomeAssistant, lite: FakeController
) -> None:
    """Picking a Lite opens pair-setup at once; a failure shows on the code form."""
    fail_pair_setup(lite, start=[hap.BusyError("M2")])
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "pick"}
    )
    assert pick_options(result) == {HKID.lower(): "Mysa-d4e5f6 (Mysa Baseboard Lite)"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"device": HKID.lower()}
    )
    assert result["step_id"] == "pair"
    assert result["errors"] == {"base": "busy"}

    result = await submit_code(hass, result)
    assert result["step_id"] == "cloud_offer"


# ---- finishing pair-setup ---------------------------------------------------


@pytest.mark.parametrize(
    ("error", "key"),
    [
        pytest.param(hap.MaxPeersError("M4"), "max_peers", id="max_peers"),
        pytest.param(
            hap.AccessoryDisconnectedError("connection lost"),
            "cannot_connect_device",
            id="interrupted",
        ),
        pytest.param(hap.UnknownError("M4"), "pairing_failed", id="protocol_error"),
    ],
)
async def test_pair_setup_finish_error_then_retry(
    hass: HomeAssistant, lite: FakeController, error: Exception, key: str
) -> None:
    """A pairing the Lite didn't complete stores nothing and can be repeated."""
    fail_pair_setup(lite, finish=[error])
    result = await discovered(hass)

    result = await submit_code(hass, result, remember=True)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair"
    assert result["errors"] == {"base": key}
    assert await async_load_pending_pairings(hass) == {}
    assert await homekit_codes(hass).async_count() == 0

    result = await submit_code(hass, result, remember=True)
    assert result["step_id"] == "cloud_offer"
    assert (await async_load_pending_pairings(hass))[HKID.lower()][
        "pairing"
    ] == PAIRING_DATA
    assert await homekit_codes(hass).async_count() == 1
    result = await finish_local_only(hass, result)
    (subentry,) = result["result"].subentries.values()
    assert subentry.data[CONF_PAIRING] == PAIRING_DATA


async def test_pairing_that_cannot_be_saved_is_rolled_back(
    hass: HomeAssistant, lite: FakeController
) -> None:
    """If Home Assistant can't store the new keys, the Lite is told to drop them."""
    result = await discovered(hass)

    with (
        patch.object(
            PairingStore, "async_save", AsyncMock(side_effect=OSError("disk full"))
        ),
        patch.object(FakePairing, "remove_pairing", AsyncMock()) as remove_pairing,
    ):
        result = await submit_code(hass, result, remember=True)
    assert result["step_id"] == "pair"
    assert result["errors"] == {"base": "pairing_failed"}
    remove_pairing.assert_awaited_once_with(PAIRING_DATA["iOSPairingId"])
    assert await async_load_pending_pairings(hass) == {}
    assert await homekit_codes(hass).async_count() == 0

    result = await submit_code(hass, result, remember=True)
    assert result["step_id"] == "cloud_offer"
    assert (await async_load_pending_pairings(hass))[HKID.lower()][
        "pairing"
    ] == PAIRING_DATA
    assert await homekit_codes(hass).async_count() == 1


async def test_cleanup_failure_after_pairing_does_not_fail_setup(
    hass: HomeAssistant, lite: FakeController
) -> None:
    """Old recovery records that can't be tidied don't undo a good pairing."""
    result = await discovered(hass)

    with patch.object(
        PairingStore, "async_retire_matching", AsyncMock(side_effect=OSError("busy"))
    ):
        result = await submit_code(hass, result)
    assert result["step_id"] == "cloud_offer"
    assert (await async_load_pending_pairings(hass))[HKID.lower()][
        "pairing"
    ] == PAIRING_DATA


# ---- resuming a saved pairing -----------------------------------------------


@pytest.mark.parametrize(
    ("error", "key"),
    [
        pytest.param(
            hap.AccessoryDisconnectedError("asleep"),
            "cannot_connect_device",
            id="unreachable",
        ),
        pytest.param(hap.UnknownError("M1"), "pairing_failed", id="protocol_error"),
    ],
)
async def test_resume_read_error_keeps_the_saved_pairing(
    hass: HomeAssistant, controller: FakeController, error: Exception, key: str
) -> None:
    """A saved pairing that can't be read now is kept and tried again."""
    await save_pending(hass)
    pairing = controller.aliases[HKID]

    with patch.object(
        pairing, "list_accessories_and_characteristics", AsyncMock(side_effect=error)
    ):
        result = await discovered(hass, paired=True)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair"
    assert result["errors"] == {"base": key}
    assert (await async_load_pending_pairings(hass))[HKID.lower()][
        "pairing"
    ] == PAIRING_DATA

    # The saved keys are used again; the Lite is not asked to pair twice.
    fail_pair_setup(controller, start=[AssertionError("pair-setup started")])
    result = await submit_code(hass, result)
    assert result["step_id"] == "cloud_offer"
    result = await finish_local_only(hass, result)
    (subentry,) = result["result"].subentries.values()
    assert subentry.data[CONF_PAIRING] == PAIRING_DATA


async def test_resume_with_rejected_keys_pairs_again(
    hass: HomeAssistant, controller: FakeController
) -> None:
    """Keys a reset Lite no longer accepts are dropped; the code pairs it anew."""
    await save_pending(hass)
    pairing = controller.aliases[HKID]

    with patch.object(
        pairing,
        "list_accessories_and_characteristics",
        AsyncMock(side_effect=hap.AuthenticationError("M4")),
    ):
        result = await discovered(hass, paired=True)
    assert result["step_id"] == "pair"
    assert result["errors"] == {"base": "pairing_failed"}
    assert await async_load_pending_pairings(hass) == {}

    reset_lite(controller)
    result = await submit_code(hass, result)
    assert result["step_id"] == "cloud_offer"
    assert (await async_load_pending_pairings(hass))[HKID.lower()][
        "pairing"
    ] == PAIRING_DATA


async def test_discovery_of_reset_thermostat_drops_its_saved_pairing(
    hass: HomeAssistant, lite: FakeController
) -> None:
    """Keys saved for a Lite that now advertises as unpaired are deleted."""
    await save_pending(hass)
    result = await discovered(hass)
    assert result["step_id"] == "pair"
    assert not result["errors"]
    assert await async_load_pending_pairings(hass) == {}

    result = await submit_code(hass, result)
    assert result["step_id"] == "cloud_offer"
    assert (await async_load_pending_pairings(hass))[HKID.lower()][
        "pairing"
    ] == PAIRING_DATA


async def test_resume_ignores_a_failed_close(
    hass: HomeAssistant, controller: FakeController
) -> None:
    """A connection that won't close cleanly doesn't spoil a resumed pairing."""
    await save_pending(hass)

    with patch.object(
        controller.aliases[HKID],
        "close",
        AsyncMock(side_effect=hap.AccessoryDisconnectedError("already gone")),
    ):
        result = await discovered(hass, paired=True)
    assert result["step_id"] == "cloud_offer"


async def test_pick_resumes_a_saved_pairing(
    hass: HomeAssistant, controller: FakeController
) -> None:
    """A pairing left by an interrupted setup is offered again, without the code."""
    await save_pending(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "pick"}
    )
    assert pick_options(result) == {HKID.lower(): RESUME_LABEL}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"device": HKID.lower()}
    )
    result = await finish_local_only(hass, result)
    (subentry,) = result["result"].subentries.values()
    assert subentry.data[CONF_PAIRING] == PAIRING_DATA


async def test_pick_resume_while_unreachable_then_retry(
    hass: HomeAssistant, controller: FakeController
) -> None:
    """Resuming from the list while the Lite is away can be retried."""
    await save_pending(hass)
    pairing = controller.aliases[HKID]
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "pick"}
    )

    pairing.available = False
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"device": HKID.lower()}
    )
    assert result["step_id"] == "pair"
    assert result["errors"] == {"base": "cannot_connect_device"}

    pairing.available = True
    result = await submit_code(hass, result)
    assert result["step_id"] == "cloud_offer"


async def save_unreadable_record(hass: HomeAssistant) -> None:
    """Leave a saved record that has a name but no keys."""
    await Store[dict[str, Any]](
        hass, 1, PENDING_PAIRINGS_STORAGE_KEY, private=True
    ).async_save({HKID.lower(): {"name": "Living Room", "model": "BB-V2-0-L"}})


async def test_unreadable_saved_record_is_replaced_after_a_reset(
    hass: HomeAssistant, controller: FakeController
) -> None:
    """A saved record without keys can't be resumed; a reset Lite pairs afresh."""
    await save_unreadable_record(hass)
    result = await discovered(hass, paired=True)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair"
    assert result["errors"] == {"base": "pairing_failed"}

    # Nothing in this flow can use the record. Resetting the thermostat makes
    # it advertise as unpaired, and that discovery deletes the record.
    hass.config_entries.flow.async_abort(result["flow_id"])
    reset_lite(controller)
    result = await discovered(hass)
    assert result["step_id"] == "pair"
    assert not result["errors"]
    assert await async_load_pending_pairings(hass) == {}
    result = await submit_code(hass, result)
    assert result["step_id"] == "cloud_offer"


@pytest.mark.xfail(
    strict=True,
    reason="Picking a saved record without keys leaves the flow without a "
    "HomeKit ID, so the next submit fails an assert in _async_start_pairing",
)
async def test_picked_unreadable_record_then_pair_with_code(
    hass: HomeAssistant, controller: FakeController
) -> None:
    """A saved record without keys, picked from the list, doesn't trap the flow."""
    await save_unreadable_record(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "pick"}
    )
    assert pick_options(result) == {HKID.lower(): RESUME_LABEL}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"device": HKID.lower()}
    )
    assert result["step_id"] == "pair"
    assert result["errors"] == {"base": "pairing_failed"}

    reset_lite(controller)
    result = await submit_code(hass, result)
    assert result["step_id"] == "cloud_offer"


# ---- the list of thermostats ------------------------------------------------


async def test_pick_finds_nothing_then_looks_again(hass: HomeAssistant) -> None:
    """With no Lite on the network the list says so; submitting looks again."""
    controller = await make_controller(paired=False)
    with homekit(controller):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "pick"}
        )
        assert result["step_id"] == "pick"
        assert result["errors"] == {"base": "no_devices"}

        controller.discoveries[HKID] = LiteDiscovery(controller, lite_accessories())
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        assert result["step_id"] == "pick"
        assert not result["errors"]
        assert list(pick_options(result)) == [HKID.lower()]

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"device": HKID.lower()}
        )
        assert result["step_id"] == "pair"
        result = await submit_code(hass, result)
    assert result["step_id"] == "cloud_offer"


async def test_pick_drops_saved_pairing_of_a_reset_thermostat(
    hass: HomeAssistant, lite: FakeController
) -> None:
    """A Lite advertising as unpaired is listed as new; its old keys are deleted."""
    await save_pending(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "pick"}
    )
    assert pick_options(result) == {HKID.lower(): "Mysa-d4e5f6 (Mysa Baseboard Lite)"}
    assert await async_load_pending_pairings(hass) == {}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"device": HKID.lower()}
    )
    assert result["step_id"] == "pair"
    assert not result["errors"]


async def test_pick_leaves_out_a_configured_thermostat(
    hass: HomeAssistant, lite: FakeController
) -> None:
    """A thermostat that is already set up isn't offered a second time."""
    entry = hub_entry(signed_in=False)
    entry.add_to_hass(hass)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_THERMOSTAT),
        context={"source": config_entries.SOURCE_USER},
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "pick"}
    )
    assert result["step_id"] == "pick"
    assert result["errors"] == {"base": "no_devices"}


async def test_wifi_help_returns_to_the_menu(hass: HomeAssistant) -> None:
    """The Wi-Fi help page leads back to the choice of how to add a thermostat."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "wifi_help"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "wifi_help"
    assert result["description_placeholders"]["url"].startswith("https://")

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "user"
    assert result["menu_options"] == ["pick", "cloud_login", "wifi_help"]
