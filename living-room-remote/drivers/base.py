"""Base interface and registry for direct device drivers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Callable


class DeviceDriver(ABC):
    """Uniform interface shared by every device integration driver.

    Every driver implements four basic jobs:
      - discover(context): find candidate devices on the LAN or in HA
      - pair(params): pair or verify access (no-op for open LAN protocols)
      - send_command(command, params): send a direct command to the device
      - status(): report current online/power/state info
    """

    driver_type: str = ""
    display_name: str = ""
    supports_pairing: bool = False
    supports_volume: bool = False

    def __init__(self, device: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> None:
        self.device: dict[str, Any] = dict(device or {})
        self.config: dict[str, Any] = dict(self.device.get("config") or {})
        self.context: dict[str, Any] = dict(context or {})

    @property
    def device_id(self) -> str:
        return str(self.device.get("id") or self.driver_type)

    @property
    def device_name(self) -> str:
        return str(self.device.get("name") or self.display_name or self.driver_type)

    @classmethod
    def describe(cls) -> dict[str, Any]:
        return {
            "type": cls.driver_type,
            "name": cls.display_name,
            "supports_pairing": cls.supports_pairing,
            "supports_volume": cls.supports_volume,
        }

    @classmethod
    @abstractmethod
    def discover(cls, context: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Discover candidate devices for this driver."""

    @abstractmethod
    def pair(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Pair or authenticate this device."""

    @abstractmethod
    def send_command(self, command: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Send a direct command to the device."""

    @abstractmethod
    def status(self) -> dict[str, Any]:
        """Return current device status."""


class DriverRegistry:
    """Registry mapping device types to their DeviceDriver classes."""

    def __init__(self) -> None:
        self._drivers: dict[str, type[DeviceDriver]] = {}

    def register(self, driver_cls: type[DeviceDriver], aliases: tuple[str, ...] = ()) -> None:
        if not driver_cls.driver_type:
            raise ValueError("Driver class must define driver_type")
        self._drivers[driver_cls.driver_type] = driver_cls
        for alias in aliases:
            self._drivers[alias] = driver_cls

    def get_class(self, driver_type: str) -> type[DeviceDriver] | None:
        return self._drivers.get(str(driver_type or "").strip().lower())

    def list_drivers(self) -> list[dict[str, Any]]:
        seen: set[type[DeviceDriver]] = set()
        out: list[dict[str, Any]] = []
        for cls in self._drivers.values():
            if cls not in seen:
                seen.add(cls)
                out.append(cls.describe())
        return out

    def create(
        self,
        device: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> DeviceDriver | None:
        cls = self.get_class(str(device.get("type") or ""))
        if not cls:
            return None
        return cls(device=device, context=context)

    def discover_all(
        self,
        driver_type: str = "",
        context: dict[str, Any] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        if driver_type:
            cls = self.get_class(driver_type)
            if not cls:
                return {}
            return {cls.driver_type: cls.discover(context=context)}
        results: dict[str, list[dict[str, Any]]] = {}
        seen: set[type[DeviceDriver]] = set()
        for cls in self._drivers.values():
            if cls in seen:
                continue
            seen.add(cls)
            try:
                results[cls.driver_type] = cls.discover(context=context)
            except Exception:
                results[cls.driver_type] = []
        return results
