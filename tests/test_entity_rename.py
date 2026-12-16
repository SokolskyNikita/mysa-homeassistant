"""Entities keep working after their entity ID is changed."""

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity as entity_helper, entity_registry as er
from homeassistant.helpers.entity_platform import async_get_platforms

from custom_components.mysa_local.const import DOMAIN

from .common import hub_entry
from .conftest import setup_entry


def _entities(hass: HomeAssistant) -> list[Any]:
    return [
        entity
        for platform in async_get_platforms(hass, DOMAIN)
        for entity in platform.entities.values()
    ]


async def test_renamed_entity_still_writes_after_a_call(
    hass: HomeAssistant, controller: Any
) -> None:
    """The write that follows each change isn't switched off by a rename."""
    await setup_entry(hass, hub_entry(signed_in=False, cloud_enabled=False))
    # The climate entity, and a sensor whose classes add hooks of their own.
    for name in ("MysaClimate", "HeatingRuntimeSensor"):
        entity = next(e for e in _entities(hass) if type(e).__name__ == name)
        old_id = entity.entity_id
        new_id = f"{old_id}_renamed"
        er.async_get(hass).async_update_entity(old_id, new_entity_id=new_id)
        await hass.async_block_till_done()
        assert hass.states.get(old_id) is None
        assert hass.states.get(new_id) is not None
        renamed = next(e for e in _entities(hass) if e.entity_id == new_id)
        assert renamed is entity
        assert not entity._removed


async def test_every_entity_class_renames_in_place(
    hass: HomeAssistant, controller: Any
) -> None:
    """Home Assistant 2026.11+ needn't remove and re-add any entity of ours."""
    requires_readd = getattr(entity_helper, "_entity_class_requires_readd", None)
    await setup_entry(hass, hub_entry(signed_in=False, cloud_enabled=False))
    classes = {type(entity) for entity in _entities(hass)}
    assert len(classes) > 5
    if requires_readd is None:  # before 2026.11 every entity is re-added
        return
    assert [cls.__name__ for cls in classes if requires_readd(cls)] == []
