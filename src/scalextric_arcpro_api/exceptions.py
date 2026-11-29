"""Custom exceptions for the scalextric_arcpro_api library."""

from __future__ import annotations


class ScxBleError(Exception):
    """Base exception for all scalextric_arcpro_api errors."""


class DeviceNotFoundError(ScxBleError):
    """Raised when no Scalextric ARC powerbase is found during discovery."""


class NotConnectedError(ScxBleError):
    """Raised when an operation requires an active BLE connection."""


class CharacteristicNotFoundError(ScxBleError):
    """Raised when an expected GATT characteristic is not present on the device."""


class ProtocolError(ScxBleError):
    """Raised when a BLE payload is malformed or a parameter is out of valid range."""
