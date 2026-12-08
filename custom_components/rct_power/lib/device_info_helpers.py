from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo

from ..const import BATTERY_MODEL, DOMAIN, INVERTER_MODEL, NAME
from .entity import RctPowerEntity

# Device identity must be polled even when diagnostic sensor entities are omitted.
DEVICE_INFO_OBJECT_NAMES = (
    "inverter_sn",
    "battery.bms_sn",
    "android_description",
    "svnversion",
    "battery.bms_software_version",
)


def valid_serial_number(value: object) -> str | None:
    """Never turn missing API data into a shared placeholder identifier."""
    if not isinstance(value, str) or value.strip().lower() in (
        "",
        "none",
        "unknown",
        "unavailable",
    ):
        return None
    return value


def inverter_serial_number(entity: RctPowerEntity) -> str | None:
    """Use the already verified config-entry identity during partial API failures."""
    return valid_serial_number(
        entity.get_valid_api_response_value_by_name("inverter_sn", None)
    ) or valid_serial_number(entity.config_entry.unique_id)


def get_inverter_device_info(entity: RctPowerEntity) -> DeviceInfo | None:
    inverter_sn = inverter_serial_number(entity)
    if inverter_sn is None:
        return None

    return DeviceInfo(
        identifiers={(DOMAIN, inverter_sn)},
        serial_number=inverter_sn,
        name=str(
            entity.get_valid_api_response_value_by_name("android_description", ""),
        ),
        sw_version=str(entity.get_valid_api_response_value_by_name("svnversion", "")),
        model=INVERTER_MODEL,
        manufacturer=NAME,
    )


def get_battery_device_info(entity: RctPowerEntity) -> DeviceInfo | None:
    bms_sn = valid_serial_number(
        entity.get_valid_api_response_value_by_name("battery.bms_sn", None)
    )
    if bms_sn is None:
        return None

    info = DeviceInfo(
        identifiers={(DOMAIN, bms_sn)},
        serial_number=bms_sn,
        name=f"Battery at {entity.get_valid_api_response_value_by_name('android_description', '')}",
        sw_version=str(
            entity.get_valid_api_response_value_by_name(
                "battery.bms_software_version", ""
            )
        ),
        model=BATTERY_MODEL,
        manufacturer=NAME,
    )
    if inverter_sn := inverter_serial_number(entity):
        info["via_device"] = (DOMAIN, inverter_sn)
    return info
