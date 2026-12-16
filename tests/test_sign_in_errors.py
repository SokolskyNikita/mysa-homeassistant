"""Sign-in error paths in reauthentication, the options and first setup."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant import config_entries
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from mysa_client.cloud import (
    MysaAuthError,
    MysaConnectionError,
    MysaUnsupportedChallengeError,
)
import pytest

from custom_components.mysa_local.const import (
    CONF_CLOUD_ENABLED,
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
    DOMAIN,
)

from .common import EMAIL, PASSWORD, REFRESH_TOKEN, USER_ID, FakeCloud, hub_entry
from .conftest import setup_entry
from .harness import MockConfigEntry

# Flows leave entry reloads running; finish them before patches are undone.
pytestmark = pytest.mark.usefixtures("drain_background_tasks")

OLD_TOKEN = "expired-token"
CREDENTIALS = {CONF_EMAIL: EMAIL, CONF_PASSWORD: PASSWORD}


async def expired_sign_in(
    hass: HomeAssistant, cloud: FakeCloud
) -> tuple[MockConfigEntry, dict[str, Any]]:
    """Set up an entry whose sign-in expired; return it and its reauth flow."""
    cloud.refresh_ok = False
    entry = hub_entry(refresh_token=OLD_TOKEN)
    await setup_entry(hass, entry)
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["context"]["source"] == "reauth"
    cloud.refresh_ok = True
    return entry, flow


@pytest.mark.usefixtures("controller")
async def test_reauth_wrong_password_then_right(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """A mistyped password keeps the old sign-in and asks again."""
    entry, flow = await expired_sign_in(hass, cloud)

    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_EMAIL: EMAIL, CONF_PASSWORD: "mistyped"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.data[CONF_REFRESH_TOKEN] == OLD_TOKEN

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], CREDENTIALS
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_REFRESH_TOKEN] == REFRESH_TOKEN
    assert CONF_PASSWORD not in entry.data


@pytest.mark.parametrize(
    ("error", "key"),
    [
        pytest.param(MysaConnectionError("down"), "cannot_connect", id="offline"),
        pytest.param(
            MysaUnsupportedChallengeError("SMS_MFA"), "mfa_unsupported", id="mfa"
        ),
        pytest.param(MysaAuthError("odd answer"), "unknown", id="unknown"),
    ],
)
@pytest.mark.usefixtures("controller")
async def test_reauth_sign_in_error_then_retry(
    hass: HomeAssistant, cloud: FakeCloud, error: Exception, key: str
) -> None:
    """A sign-in Mysa didn't complete shows why; the next try can succeed."""
    entry, flow = await expired_sign_in(hass, cloud)

    with patch(
        "custom_components.mysa_local.flows.account.async_sign_in",
        AsyncMock(side_effect=error),
    ):
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], CREDENTIALS
        )
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": key}
    assert entry.data[CONF_REFRESH_TOKEN] == OLD_TOKEN

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], CREDENTIALS
    )
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_REFRESH_TOKEN] == REFRESH_TOKEN


@pytest.mark.usefixtures("controller")
async def test_reauth_when_the_new_sign_in_is_refused_at_once(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """A sign-in Mysa's API turns away isn't papered over by the device list."""
    entry, flow = await expired_sign_in(hass, cloud)

    # The password is accepted, but the first request with the new token is
    # refused and the token can't be renewed.
    cloud.bootstrap_status = 401
    cloud.refresh_ok = False
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], CREDENTIALS
    )
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.data[CONF_REFRESH_TOKEN] == OLD_TOKEN

    cloud.bootstrap_status = None
    cloud.refresh_ok = True
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], CREDENTIALS
    )
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_REFRESH_TOKEN] == REFRESH_TOKEN


@pytest.mark.usefixtures("controller")
async def test_reauth_with_another_account_is_refused(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """Signing in as someone else changes nothing; the right account still works."""
    entry, flow = await expired_sign_in(hass, cloud)
    other_user = "00000000-0000-4000-8000-0000000000b2"

    cloud.bootstrap["data"]["user"]["Id"] = other_user
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], CREDENTIALS
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert entry.data[CONF_REFRESH_TOKEN] == OLD_TOKEN
    assert entry.data[CONF_USER_ID] == USER_ID

    cloud.bootstrap["data"]["user"]["Id"] = USER_ID
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], CREDENTIALS
    )
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_REFRESH_TOKEN] == REFRESH_TOKEN
    assert entry.data[CONF_USER_ID] == USER_ID


@pytest.mark.usefixtures("controller")
async def test_options_sign_in_wrong_password_then_right(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """Adding the Mysa sign-in later: a wrong password stores nothing."""
    entry = hub_entry(signed_in=False, cloud_enabled=False)
    await setup_entry(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "sign_in"}
    )
    assert result["step_id"] == "sign_in"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_EMAIL: EMAIL, CONF_PASSWORD: "mistyped"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "sign_in"
    assert result["errors"] == {"base": "invalid_auth"}
    assert CONF_REFRESH_TOKEN not in entry.data

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], CREDENTIALS
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.data[CONF_REFRESH_TOKEN] == REFRESH_TOKEN
    assert entry.data[CONF_USER_ID] == USER_ID
    assert entry.options[CONF_CLOUD_ENABLED] is True


async def test_setup_sign_in_when_mysa_api_refuses_then_recovers(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """A sign-in that works while Mysa's API refuses every request is an error."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "cloud_login"}
    )

    cloud.backend_status = 403
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], CREDENTIALS
    )
    assert result["step_id"] == "cloud_login"
    assert result["errors"] == {"base": "unknown"}

    cloud.backend_status = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], CREDENTIALS
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "cloud_devices"


async def test_setup_with_an_account_that_has_no_thermostats(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    """Signing in to an empty account still sets up, with nothing to pick."""
    cloud.remove_from_account()
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "cloud_login"}
    )
    with patch("custom_components.mysa_local.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], CREDENTIALS
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_REFRESH_TOKEN] == REFRESH_TOKEN
    assert result["result"].subentries == {}
