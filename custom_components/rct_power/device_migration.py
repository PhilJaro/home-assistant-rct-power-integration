"""Repair devices created with missing serial numbers without renaming entities."""

from __future__ import annotations

from collections.abc import Sequence

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, LOGGER
from .lib.entity import RctPowerEntity


@callback
def async_repair_device_assignments(
    hass: HomeAssistant, entry: ConfigEntry, entities: Sequence[RctPowerEntity]
) -> None:
    """Move known entities, then remove only empty legacy placeholder devices."""
    devices = dr.async_get(hass)
    registry = er.async_get(hass)
    placeholders = [
        device
        for device in dr.async_entries_for_config_entry(devices, entry.entry_id)
        if any(
            identifier[0] == DOMAIN
            and str(identifier[-1]).strip().lower()
            in ("", "none", "unknown", "unavailable")
            for identifier in device.identifiers
        )
    ]
    if not placeholders:
        return
    placeholder_ids = {device.id for device in placeholders}
    for entity in entities:
        if not (unique_id := entity.unique_id):
            continue
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
        registered = registry.async_get(entity_id) if entity_id else None
        if registered is None or registered.device_id not in placeholder_ids:
            continue
        # Unknown serial numbers must not create another placeholder device.
        if (info := entity.device_info) is None:
            continue
        target = devices.async_get_or_create(config_entry_id=entry.entry_id, **info)
        original = devices.async_get(registered.device_id)
        if original is not None and original.area_id and target.area_id is None:
            devices.async_update_device(target.id, area_id=original.area_id)
        registry.async_update_entity(registered.entity_id, device_id=target.id)

    # Utility meters can share the source's device. Move only helpers with a
    # proven source in this config entry; unknown/foreign entities block removal.
    for device in placeholders:
        for registered in er.async_entries_for_device(registry, device.id):
            if registered.platform != "utility_meter" or not registered.config_entry_id:
                continue
            helper = hass.config_entries.async_get_entry(registered.config_entry_id)
            if helper is None or helper.domain != "utility_meter":
                continue
            source_id = helper.options.get("source", helper.data.get("source"))
            source = (
                registry.async_get(source_id) if isinstance(source_id, str) else None
            )
            if (
                source is not None
                and source.config_entry_id == entry.entry_id
                and source.device_id is not None
                and source.device_id not in placeholder_ids
            ):
                registry.async_update_entity(
                    registered.entity_id, device_id=source.device_id
                )
        if er.async_entries_for_device(registry, device.id):
            continue
        if any(other.via_device_id == device.id for other in devices.devices.values()):
            continue
        devices.async_remove_device(device.id)
        LOGGER.info("Removed empty legacy RCT placeholder device %s", device.id)
