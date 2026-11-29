"""Event listener interfaces and async-capable event dispatcher."""

from __future__ import annotations

import contextlib
import inspect
import logging
from collections.abc import Callable
from enum import Enum
from typing import Any, Generic, TypeVar

from .models import (
    CarIdState,
    CommandState,
    ConnectionState,
    DisconnectEvent,
    PracticeSessionCarState,
    SlotState,
    ThrottleProfile,
    ThrottleState,
    TrackState,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")
EventCallback = Callable[[T], Any]
Unsubscribe = Callable[[], None]


class EventType(str, Enum):
    """Events emitted by ScalextricArcClient."""

    CONNECTION_CHANGED = "connection_changed"
    DISCONNECTED = "disconnected"
    CAR_ID_CHANGED = "car_id_changed"
    COMMAND_CHANGED = "command_changed"
    SLOT_CHANGED = "slot_changed"
    THROTTLE_CHANGED = "throttle_changed"
    THROTTLE_PROFILE_CHANGED = "throttle_profile_changed"
    TRACK_CHANGED = "track_changed"
    PRACTICE_SESSION_CHANGED = "practice_session_changed"


class ScalextricArcListener:
    """Base listener class for receiving Scalextric ARC events.

    Subclass this and override only the hooks you care about. Both synchronous
    and ``async def`` overrides are supported.
    """

    def on_connection_changed(self, state: ConnectionState) -> Any:
        """Called when the BLE connection state or device properties change."""

    def on_disconnected(self, event: DisconnectEvent) -> Any:
        """Called when the BLE connection to the powerbase ends."""

    def on_car_id_changed(self, state: CarIdState) -> Any:
        """Called when the Car ID characteristic is read or written."""

    def on_command_changed(self, state: CommandState) -> Any:
        """Called when the Command characteristic is read or written."""

    def on_slot_changed(self, state: SlotState) -> Any:
        """Called when a Slot notification is received for a car."""

    def on_throttle_changed(self, state: ThrottleState) -> Any:
        """Called when a Throttle notification is received."""

    def on_throttle_profile_changed(self, profile: ThrottleProfile) -> Any:
        """Called when a Throttle Profile is written for a car."""

    def on_track_changed(self, state: TrackState) -> Any:
        """Called when a Track read or notification is received."""

    def on_practice_session_changed(self, state: PracticeSessionCarState) -> Any:
        """Called when a car's practice session telemetry changes."""


_LISTENER_METHOD_MAP: dict[EventType, str] = {
    EventType.CONNECTION_CHANGED: "on_connection_changed",
    EventType.DISCONNECTED: "on_disconnected",
    EventType.CAR_ID_CHANGED: "on_car_id_changed",
    EventType.COMMAND_CHANGED: "on_command_changed",
    EventType.SLOT_CHANGED: "on_slot_changed",
    EventType.THROTTLE_CHANGED: "on_throttle_changed",
    EventType.THROTTLE_PROFILE_CHANGED: "on_throttle_profile_changed",
    EventType.TRACK_CHANGED: "on_track_changed",
    EventType.PRACTICE_SESSION_CHANGED: "on_practice_session_changed",
}


class EventChannel(Generic[T]):
    """Typed pub/sub channel supporting both sync and async callbacks."""

    def __init__(self, name: str) -> None:
        self._name = name
        self._callbacks: list[EventCallback[T]] = []

    def subscribe(self, callback: EventCallback[T]) -> Unsubscribe:
        """Register a callback and return an unsubscribe callable."""
        if callback not in self._callbacks:
            self._callbacks.append(callback)

        def _unsubscribe() -> None:
            self.unsubscribe(callback)

        return _unsubscribe

    def unsubscribe(self, callback: EventCallback[T]) -> None:
        """Remove a previously registered callback if present."""
        with contextlib.suppress(ValueError):
            self._callbacks.remove(callback)

    def clear(self) -> None:
        """Remove all registered callbacks."""
        self._callbacks.clear()

    async def emit(self, payload: T) -> None:
        """Dispatch payload to all registered callbacks, isolating errors."""
        for callback in list(self._callbacks):
            try:
                result = callback(payload)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                logger.exception("Unhandled exception in '%s' listener %r", self._name, callback)


class EventDispatcher:
    """Central event bus managing per-event channels and ScalextricArcListener instances."""

    def __init__(self) -> None:
        self._channels: dict[EventType, EventChannel[Any]] = {
            event_type: EventChannel(event_type.value) for event_type in EventType
        }
        self._listener_unsubscribers: dict[int, list[Unsubscribe]] = {}

    def subscribe(self, event_type: EventType, callback: EventCallback[Any]) -> Unsubscribe:
        """Subscribe a callback to a specific EventType."""
        return self._channels[event_type].subscribe(callback)

    def unsubscribe(self, event_type: EventType, callback: EventCallback[Any]) -> None:
        """Unsubscribe a callback from a specific EventType."""
        self._channels[event_type].unsubscribe(callback)

    def add_listener(self, listener: ScalextricArcListener) -> Unsubscribe:
        """Register a ScalextricArcListener object across all overridden hooks."""
        listener_id = id(listener)
        if listener_id in self._listener_unsubscribers:
            return lambda: self.remove_listener(listener)

        unsubs: list[Unsubscribe] = []
        for event_type, method_name in _LISTENER_METHOD_MAP.items():
            method = getattr(listener, method_name, None)
            if method is None:
                continue
            # Skip un-overridden no-op methods from the base class
            base_method = getattr(ScalextricArcListener, method_name, None)
            if (
                base_method is not None
                and getattr(type(listener), method_name, None) is base_method
            ):
                continue
            unsubs.append(self._channels[event_type].subscribe(method))

        self._listener_unsubscribers[listener_id] = unsubs
        return lambda: self.remove_listener(listener)

    def remove_listener(self, listener: ScalextricArcListener) -> None:
        """Unregister a previously added ScalextricArcListener."""
        unsubs = self._listener_unsubscribers.pop(id(listener), None)
        if unsubs:
            for unsub in unsubs:
                unsub()

    async def emit(self, event_type: EventType, payload: Any) -> None:
        """Emit an event payload to all subscribers of event_type."""
        await self._channels[event_type].emit(payload)

    def clear(self) -> None:
        """Clear all registered callbacks and listeners."""
        for channel in self._channels.values():
            channel.clear()
        self._listener_unsubscribers.clear()
