"""Device integration drivers for Living Room Remote."""

from __future__ import annotations

from drivers.base import DeviceDriver, DriverRegistry
from drivers.denon import DenonDriver
from drivers.dock_ir import DockIRDriver
from drivers.firetv import FireTVDriver
from drivers.ha_entity import HomeAssistantDriver
from drivers.lg_webos import LGWebOSDriver


def default_registry() -> DriverRegistry:
    registry = DriverRegistry()
    registry.register(DenonDriver)
    registry.register(LGWebOSDriver)
    registry.register(FireTVDriver)
    registry.register(DockIRDriver, aliases=("hdmi_switch_ir", "bluray_ir"))
    registry.register(HomeAssistantDriver)
    return registry


__all__ = [
    "DeviceDriver",
    "DriverRegistry",
    "DenonDriver",
    "LGWebOSDriver",
    "FireTVDriver",
    "DockIRDriver",
    "HomeAssistantDriver",
    "default_registry",
]
