"""Regression coverage for stable RCT device identities and registry repair."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock, patch

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from rctclient.registry import REGISTRY

from custom_components.rct_power import object_ids_for_update_priority
from custom_components.rct_power.const import DOMAIN, EntityUpdatePriority
from custom_components.rct_power.device_migration import async_repair_device_assignments
from custom_components.rct_power.lib.device_info_helpers import (
    get_battery_device_info,
    get_inverter_device_info,
)
from custom_components.rct_power.lib.entity import RctPowerEntity


def make_entity(
    values: dict[str, str | None], unique_id: str | None = "inverter-123"
) -> RctPowerEntity:
    return cast(
        RctPowerEntity,
        SimpleNamespace(
            config_entry=SimpleNamespace(unique_id=unique_id),
            get_valid_api_response_value_by_name=lambda name, default: values.get(
                name, default
            ),
        ),
    )


class TestDeviceIdentity(unittest.TestCase):
    def test_static_polling_includes_identity_without_extra_sensor_entities(
        self,
    ) -> None:
        polled = object_ids_for_update_priority(EntityUpdatePriority.STATIC)
        for name in (
            "inverter_sn",
            "battery.bms_sn",
            "android_description",
            "svnversion",
            "battery.bms_software_version",
        ):
            self.assertIn(REGISTRY.get_by_name(name).object_id, polled)

    def test_real_serial_numbers_keep_devices_separate(self) -> None:
        entity = make_entity(
            {"inverter_sn": "inverter-123", "battery.bms_sn": "battery-456"}
        )
        inverter = get_inverter_device_info(entity)
        battery = get_battery_device_info(entity)
        assert inverter is not None and battery is not None
        self.assertEqual(inverter["identifiers"], {(DOMAIN, "inverter-123")})
        self.assertEqual(battery["identifiers"], {(DOMAIN, "battery-456")})
        self.assertEqual(battery["via_device"], (DOMAIN, "inverter-123"))

    def test_missing_inverter_uses_existing_config_entry_identity(self) -> None:
        info = get_inverter_device_info(make_entity({}))
        assert info is not None
        self.assertEqual(info["identifiers"], {(DOMAIN, "inverter-123")})

    def test_invalid_identity_does_not_create_placeholder_devices(self) -> None:
        for serial in (None, "", "None", "unknown", "unavailable", "  "):
            with self.subTest(serial=serial):
                entity = make_entity(
                    {"inverter_sn": serial, "battery.bms_sn": serial}, unique_id=None
                )
                self.assertIsNone(get_inverter_device_info(entity))
                self.assertIsNone(get_battery_device_info(entity))

    def test_battery_without_inverter_omits_invalid_parent(self) -> None:
        info = get_battery_device_info(
            make_entity({"battery.bms_sn": "battery-456"}, unique_id=None)
        )
        assert info is not None
        self.assertNotIn("via_device", info)

    def test_missing_battery_does_not_fall_back_to_inverter(self) -> None:
        self.assertIsNone(get_battery_device_info(make_entity({})))


class TestDeviceMigration(unittest.TestCase):
    def setUp(self) -> None:
        self.placeholder = SimpleNamespace(
            id="ghost",
            identifiers={(DOMAIN, "None")},
            area_id="solar",
            via_device_id=None,
        )
        self.inverter = SimpleNamespace(
            id="inverter",
            identifiers={(DOMAIN, "inverter-123")},
            area_id=None,
            via_device_id=None,
        )
        self.battery = SimpleNamespace(
            id="battery",
            identifiers={(DOMAIN, "battery-456")},
            area_id=None,
            via_device_id="inverter",
        )
        self.device_map = {
            d.id: d for d in (self.placeholder, self.inverter, self.battery)
        }
        self.source = SimpleNamespace(
            entity_id="sensor.original_total",
            unique_id="original-uid",
            platform=DOMAIN,
            config_entry_id="rct-entry",
            device_id="ghost",
            disabled_by="user",
        )
        self.helper = SimpleNamespace(
            entity_id="sensor.original_month",
            unique_id="helper-uid",
            platform="utility_meter",
            config_entry_id="helper-entry",
            device_id="ghost",
        )
        self.entity_map = {e.entity_id: e for e in (self.source, self.helper)}
        self.device_registry = Mock()
        self.device_registry.devices = self.device_map
        self.device_registry.async_get.side_effect = self.device_map.get
        self.device_registry.async_get_or_create.return_value = self.inverter
        self.device_registry.async_remove_device.side_effect = self.device_map.pop
        self.device_registry.async_update_device.side_effect = (
            lambda device_id, **kwargs: self.device_map[device_id].__dict__.update(
                kwargs
            )
        )
        self.entity_registry = Mock()
        self.entity_registry.async_get.side_effect = self.entity_map.get
        self.entity_registry.async_get_entity_id.return_value = self.source.entity_id
        self.entity_registry.async_update_entity.side_effect = (
            lambda entity_id, **kwargs: self.entity_map[entity_id].__dict__.update(
                kwargs
            )
        )
        self.hass = Mock(spec=HomeAssistant)
        self.hass.config_entries = Mock()
        self.hass.config_entries.async_get_entry.return_value = SimpleNamespace(
            domain="utility_meter", data={}, options={"source": self.source.entity_id}
        )
        self.entry = cast(ConfigEntry, SimpleNamespace(entry_id="rct-entry"))
        self.entity = cast(
            RctPowerEntity,
            SimpleNamespace(
                unique_id="original-uid",
                device_info=DeviceInfo(identifiers={(DOMAIN, "inverter-123")}),
            ),
        )
        module = "custom_components.rct_power.device_migration"
        for name, value in (
            ("dr.async_get", self.device_registry),
            ("er.async_get", self.entity_registry),
        ):
            patcher = patch(f"{module}.{name}", return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch(
            f"{module}.dr.async_entries_for_config_entry",
            side_effect=lambda *args: list(self.device_map.values()),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch(
            f"{module}.er.async_entries_for_device",
            side_effect=lambda registry, device_id: [
                e for e in self.entity_map.values() if e.device_id == device_id
            ],
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_move_disabled_entity_and_helper_without_renaming_then_remove_ghost(
        self,
    ) -> None:
        source_before = dict(self.source.__dict__)
        helper_before = dict(self.helper.__dict__)
        async_repair_device_assignments(self.hass, self.entry, [self.entity])
        self.assertEqual(
            self.source.__dict__, {**source_before, "device_id": "inverter"}
        )
        self.assertEqual(
            self.helper.__dict__, {**helper_before, "device_id": "inverter"}
        )
        self.assertEqual(self.inverter.area_id, "solar")
        self.assertNotIn("ghost", self.device_map)
        self.assertIn("battery", self.device_map)

    def test_unknown_entities_prevent_device_removal(self) -> None:
        self.entity_map["sensor.unrelated"] = SimpleNamespace(
            entity_id="sensor.unrelated", platform="other", device_id="ghost"
        )
        async_repair_device_assignments(self.hass, self.entry, [self.entity])
        self.assertIn("ghost", self.device_map)
        self.device_registry.async_remove_device.assert_not_called()

    def test_missing_serial_keeps_entities_and_device(self) -> None:
        self.entity = cast(
            RctPowerEntity, SimpleNamespace(unique_id="original-uid", device_info=None)
        )
        async_repair_device_assignments(self.hass, self.entry, [self.entity])
        self.assertEqual(self.source.device_id, "ghost")
        self.assertEqual(self.helper.device_id, "ghost")
        self.assertIn("ghost", self.device_map)

    def test_parent_relationship_prevents_device_removal(self) -> None:
        self.battery.via_device_id = "ghost"
        async_repair_device_assignments(self.hass, self.entry, [self.entity])
        self.assertIn("ghost", self.device_map)

    def test_repair_is_idempotent(self) -> None:
        async_repair_device_assignments(self.hass, self.entry, [self.entity])
        self.device_registry.reset_mock()
        self.entity_registry.reset_mock()
        async_repair_device_assignments(self.hass, self.entry, [self.entity])
        self.device_registry.async_remove_device.assert_not_called()
        self.entity_registry.async_update_entity.assert_not_called()


if __name__ == "__main__":
    unittest.main()
