"""Async BLE client for Scalextric ARC (ONE, AIR, PRO) powerbases."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from typing import Any

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

from .constants import (
    CAR_ID_UUID,
    CHARACTERISTIC_NAMES,
    COMMAND_UUID,
    MAX_CAR_ID,
    MIN_CAR_ID,
    MODEL_NUMBER_UUID,
    NUM_CARS,
    SCALEXTRIC_ARC_DEVICE_NAME,
    SCALEXTRIC_ARC_SERVICE_UUID,
    SLOT_UUID,
    THROTTLE_PROFILE_UUIDS,
    THROTTLE_UUID,
    TRACK_UUID,
)
from .events import EventCallback, EventDispatcher, EventType, ScalextricArcListener, Unsubscribe
from .exceptions import (
    CharacteristicNotFoundError,
    DeviceNotFoundError,
    NotConnectedError,
    ProtocolError,
)
from .models import (
    CarIdState,
    CommandState,
    CommandType,
    ConnectionState,
    ConnectionStateType,
    DisconnectEvent,
    GattCharacteristicInfo,
    PracticeSessionCarState,
    SlotState,
    ThrottleProfile,
    ThrottleState,
    TrackState,
)
from .practice import PracticeSessionTracker
from .protocol import (
    decode_car_id,
    decode_command,
    decode_slot_packet,
    decode_throttle,
    decode_track,
    encode_car_id,
    encode_command,
    encode_throttle_profile,
)
from .state import SlotTracker, ThrottleTracker

logger = logging.getLogger(__name__)

BleakClientFactory = Callable[..., Any]


def _extract_device_metadata(
    target: str | BLEDevice,
    adv_data: AdvertisementData | None = None,
) -> tuple[int | None, dict[str, Any]]:
    """Extract RSSI and device properties from a BLEDevice and optional AdvertisementData."""
    rssi: int | None = None
    props: dict[str, Any] = {}

    if isinstance(target, BLEDevice):
        props["address"] = target.address
        if target.name:
            props["name"] = target.name.strip()
        if isinstance(target.details, dict):
            if "path" in target.details:
                props["path"] = str(target.details["path"])
            bluez_props = target.details.get("props")
            if isinstance(bluez_props, dict):
                for key, value in bluez_props.items():
                    if isinstance(value, (str, int, float, bool, list)):
                        props[key] = value
                if "RSSI" in bluez_props and isinstance(bluez_props["RSSI"], int):
                    rssi = bluez_props["RSSI"]
    else:
        props["address"] = target

    if adv_data is not None:
        if adv_data.rssi is not None:
            rssi = adv_data.rssi
        if adv_data.local_name:
            props["local_name"] = adv_data.local_name.strip()
        if adv_data.service_uuids:
            props["service_uuids"] = list(adv_data.service_uuids)
        if adv_data.tx_power is not None:
            props["tx_power"] = adv_data.tx_power
        if adv_data.manufacturer_data:
            props["manufacturer_data"] = {
                k: bytes(v).hex() for k, v in adv_data.manufacturer_data.items()
            }
        if adv_data.service_data:
            props["service_data"] = {k: bytes(v).hex() for k, v in adv_data.service_data.items()}

    return rssi, props


class ScalextricArcClient:
    """Async BLE client providing full protocol control and event notifications.

    Supports use as an async context manager::

        async with ScalextricArcClient() as client:
            client.on_throttle_changed(lambda state: print(state))
            await client.send_command(CommandState(command=CommandType.POWER_ON_RACING))
    """

    def __init__(
        self,
        address: str | BLEDevice | None = None,
        *,
        connect_timeout: float = 10.0,
        client_factory: BleakClientFactory = BleakClient,
    ) -> None:
        self._target: str | BLEDevice | None = address
        self._connect_timeout = connect_timeout
        self._client_factory = client_factory

        self._client: Any | None = None
        self._available_uuids: set[str] = set()
        self._intentional_disconnect: bool = False
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._write_lock = asyncio.Lock()

        self._dispatcher = EventDispatcher()
        self._practice = PracticeSessionTracker()
        self._slot_trackers: tuple[SlotTracker, ...] = tuple(
            SlotTracker(car_id=i + 1) for i in range(NUM_CARS)
        )
        self._throttle_tracker = ThrottleTracker()

        self._connection_state = ConnectionState(state=ConnectionStateType.DISABLED)
        self._gatt_characteristics: list[GattCharacteristicInfo] = []
        self._car_id_state = CarIdState()
        self._command_state = CommandState()
        self._throttle_profiles: list[ThrottleProfile] = [
            ThrottleProfile.linear(car_id=i + 1) for i in range(NUM_CARS)
        ]
        self._track_state: TrackState | None = None

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    async def __aenter__(self) -> ScalextricArcClient:
        await self.connect()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        await self.disconnect()

    # ------------------------------------------------------------------
    # Discovery & connection lifecycle
    # ------------------------------------------------------------------

    @staticmethod
    async def discover_with_info(
        timeout: float = 10.0,
    ) -> list[tuple[BLEDevice, AdvertisementData]]:
        """Discover nearby Scalextric ARC powerbases along with their AdvertisementData."""
        discovered = await BleakScanner.discover(timeout=timeout, return_adv=True)
        matches: list[tuple[BLEDevice, AdvertisementData]] = []
        target_service = SCALEXTRIC_ARC_SERVICE_UUID.lower()

        for device, adv_data in discovered.values():
            service_uuids = {u.lower() for u in (adv_data.service_uuids or ())}
            name = (device.name or adv_data.local_name or "").strip()
            if target_service in service_uuids or name == SCALEXTRIC_ARC_DEVICE_NAME:
                matches.append((device, adv_data))

        return matches

    @staticmethod
    async def discover(timeout: float = 10.0) -> list[BLEDevice]:
        """Discover nearby Scalextric ARC powerbases."""
        return [device for device, _ in await ScalextricArcClient.discover_with_info(timeout)]

    async def connect(
        self,
        address: str | BLEDevice | None = None,
        *,
        discovery_timeout: float = 10.0,
    ) -> None:
        """Connect to a Scalextric ARC powerbase, enumerate GATT, and start notifications."""
        if self.is_connected:
            logger.debug("Already connected to Scalextric ARC.")
            return

        self._intentional_disconnect = False
        target = address if address is not None else self._target
        adv_data: AdvertisementData | None = None

        await self._set_connection_state(ConnectionState(state=ConnectionStateType.ENABLED))

        device_name: str | None = None
        device_address: str | None = None

        if target is None:
            await self._set_connection_state(ConnectionState(state=ConnectionStateType.DISCOVERING))
            discovered = await self.discover_with_info(timeout=discovery_timeout)
            if not discovered:
                await self._set_connection_state(ConnectionState(state=ConnectionStateType.ENABLED))
                raise DeviceNotFoundError("No Scalextric ARC powerbase found during BLE discovery.")
            if len(discovered) > 1:
                logger.info(
                    "Found %d Scalextric ARC powerbases; connecting to first.", len(discovered)
                )
            target, adv_data = discovered[0]

        rssi, device_properties = _extract_device_metadata(target, adv_data)

        if isinstance(target, BLEDevice):
            device_address = target.address
            device_name = target.name.strip() if target.name else None
        else:
            device_address = target

        self._target = target

        client = self._client_factory(
            target,
            disconnected_callback=self._on_ble_disconnected,
            timeout=self._connect_timeout,
        )
        await client.connect()
        self._client = client

        await self._set_connection_state(
            ConnectionState(
                state=ConnectionStateType.CONNECTED,
                address=device_address,
                name=device_name,
                rssi=rssi,
                device_properties=device_properties,
            )
        )
        logger.info("Connected to Scalextric ARC (%s).", device_address)

        try:
            await self._initialize_services()
        except Exception:
            await self.disconnect()
            raise

    async def disconnect(self) -> None:
        """Stop notifications and disconnect from the powerbase."""
        self._intentional_disconnect = True
        previous_address = self._connection_state.address

        client = self._client
        self._client = None
        was_connected = client is not None and bool(getattr(client, "is_connected", False))

        if was_connected:
            for uuid in (SLOT_UUID, THROTTLE_UUID, TRACK_UUID):
                if uuid in self._available_uuids:
                    try:
                        await client.stop_notify(uuid)
                    except Exception:
                        logger.debug("Failed to stop notifications for %s", uuid, exc_info=True)
            try:
                await client.disconnect()
            except Exception:
                logger.warning("Error while disconnecting from Scalextric ARC.", exc_info=True)

        self._available_uuids.clear()
        self._gatt_characteristics.clear()
        new_state = ConnectionState(state=ConnectionStateType.DISABLED)
        await self._set_connection_state(new_state)
        if was_connected:
            await self._dispatcher.emit(
                EventType.DISCONNECTED,
                DisconnectEvent(address=previous_address, unexpected=False, state=new_state),
            )

    def _on_ble_disconnected(self, _client: Any) -> None:
        if self._intentional_disconnect:
            return
        logger.warning("Scalextric ARC disconnected unexpectedly.")
        previous_address = self._connection_state.address
        self._client = None
        self._available_uuids.clear()
        self._gatt_characteristics.clear()

        new_state = ConnectionState(state=ConnectionStateType.ENABLED)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._connection_state = new_state
            return

        async def _notify_unexpected_disconnect() -> None:
            await self._set_connection_state(new_state)
            await self._dispatcher.emit(
                EventType.DISCONNECTED,
                DisconnectEvent(address=previous_address, unexpected=True, state=new_state),
            )

        task = loop.create_task(_notify_unexpected_disconnect())
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def _initialize_services(self) -> None:
        client = self._require_client()
        self._gatt_characteristics = []
        self._available_uuids = set()

        model_number: str | None = None

        for service in client.services:
            for char in service.characteristics:
                uuid = char.uuid.lower()
                self._available_uuids.add(uuid)
                props = tuple(char.properties)
                name = CHARACTERISTIC_NAMES.get(uuid)

                raw_value: bytes | None = None
                text_value: str | None = None
                length: int | None = None

                if "read" in props:
                    try:
                        raw_bytes = bytes(await client.read_gatt_char(char))
                        raw_value = raw_bytes
                        length = len(raw_bytes)
                        if raw_bytes:
                            if all(b >= 32 for b in raw_bytes):
                                try:
                                    text_value = raw_bytes.decode("utf-8")
                                except UnicodeDecodeError:
                                    text_value = None
                            if uuid == MODEL_NUMBER_UUID and text_value is not None:
                                model_number = text_value
                            elif uuid == CAR_ID_UUID:
                                self._car_id_state = decode_car_id(raw_bytes)
                                await self._dispatcher.emit(
                                    EventType.CAR_ID_CHANGED, self._car_id_state
                                )
                            elif uuid == COMMAND_UUID:
                                await self._apply_command_state(decode_command(raw_bytes))
                            elif uuid == TRACK_UUID:
                                self._track_state = decode_track(raw_bytes)
                                await self._dispatcher.emit(
                                    EventType.TRACK_CHANGED, self._track_state
                                )
                    except Exception:
                        logger.warning(
                            "Could not read characteristic %s (%s)", uuid, name, exc_info=True
                        )

                self._gatt_characteristics.append(
                    GattCharacteristicInfo(
                        uuid=uuid,
                        name=name,
                        value=text_value,
                        raw_value=raw_value,
                        length=length,
                        properties=props,
                    )
                )

        self._gatt_characteristics.sort(key=lambda c: c.uuid)

        if SLOT_UUID in self._available_uuids:
            await client.start_notify(SLOT_UUID, self._on_slot_notification)
        if THROTTLE_UUID in self._available_uuids:
            await client.start_notify(THROTTLE_UUID, self._on_throttle_notification)
        if TRACK_UUID in self._available_uuids:
            await client.start_notify(TRACK_UUID, self._on_track_notification)

        await self._set_connection_state(
            ConnectionState(
                state=ConnectionStateType.INITIALIZED,
                address=self._connection_state.address,
                name=self._connection_state.name,
                model_number=model_number,
                rssi=self._connection_state.rssi,
                device_properties=dict(self._connection_state.device_properties),
            )
        )
        logger.info("Scalextric ARC services initialized (model=%s).", model_number)

    # ------------------------------------------------------------------
    # BLE notification handlers
    # ------------------------------------------------------------------

    async def _on_slot_notification(self, _sender: Any, data: bytearray) -> None:
        try:
            packet_seq, car_id, sf1, sf2, pit1, pit2 = decode_slot_packet(data)
        except ProtocolError:
            logger.warning("Ignoring malformed Slot notification (%d bytes).", len(data))
            return

        tracker = self._slot_trackers[car_id - 1]
        slot_state, sf_updated, pit_updated = tracker.update(packet_seq, sf1, sf2, pit1, pit2)

        if sf_updated:
            ps_state = self._practice.record_lap_time(car_id, slot_state.lap_time)
            if ps_state is not None:  # pragma: no branch
                await self._dispatcher.emit(EventType.PRACTICE_SESSION_CHANGED, ps_state)

        if pit_updated:
            ps_state = self._practice.record_speed_trap(car_id, slot_state.speed_trap)
            if ps_state is not None:
                await self._dispatcher.emit(EventType.PRACTICE_SESSION_CHANGED, ps_state)

        await self._dispatcher.emit(EventType.SLOT_CHANGED, slot_state)

    async def _on_throttle_notification(self, _sender: Any, data: bytearray) -> None:
        try:
            decoded = decode_throttle(data)
        except ProtocolError:
            logger.warning("Ignoring malformed Throttle notification (%d bytes).", len(data))
            return

        throttle_state = self._throttle_tracker.update(decoded)

        ctrl_versions = [car.controller_version for car in throttle_state.cars]
        changed_ps = self._practice.update_controller_versions(
            ctrl_versions, throttle_state.is_digital
        )
        for ps_state in changed_ps:
            await self._dispatcher.emit(EventType.PRACTICE_SESSION_CHANGED, ps_state)

        await self._dispatcher.emit(EventType.THROTTLE_CHANGED, throttle_state)

    async def _on_track_notification(self, _sender: Any, data: bytearray) -> None:
        try:
            track_state = decode_track(data)
        except ProtocolError:
            logger.warning("Ignoring malformed Track notification (%d bytes).", len(data))
            return

        self._track_state = track_state
        await self._dispatcher.emit(EventType.TRACK_CHANGED, track_state)

    # ------------------------------------------------------------------
    # Protocol actions (read / write)
    # ------------------------------------------------------------------

    async def set_car_id(self, car_id: int, *, response: bool = True) -> CarIdState:
        """Write the Car ID characteristic (used to program a digital car's ID)."""
        client = self._require_characteristic(CAR_ID_UUID)
        payload = encode_car_id(car_id)

        async with self._write_lock:
            await client.write_gatt_char(CAR_ID_UUID, payload, response=response)

        self._car_id_state = CarIdState(car_id=car_id)
        await self._dispatcher.emit(EventType.CAR_ID_CHANGED, self._car_id_state)
        return self._car_id_state

    async def read_car_id(self) -> CarIdState:
        """Read the current Car ID characteristic value from the powerbase."""
        client = self._require_characteristic(CAR_ID_UUID)
        data = await client.read_gatt_char(CAR_ID_UUID)
        self._car_id_state = decode_car_id(data)
        await self._dispatcher.emit(EventType.CAR_ID_CHANGED, self._car_id_state)
        return self._car_id_state

    async def send_command(self, command: CommandState, *, response: bool = True) -> CommandState:
        """Write the 20-byte Command characteristic (race state, power, ghost, rumble, brake)."""
        client = self._require_characteristic(COMMAND_UUID)
        payload = encode_command(command)

        async with self._write_lock:
            await client.write_gatt_char(COMMAND_UUID, payload, response=response)

        await self._apply_command_state(command)
        return self._command_state

    async def read_command(self) -> CommandState:
        """Read the current Command characteristic value from the powerbase."""
        client = self._require_characteristic(COMMAND_UUID)
        data = await client.read_gatt_char(COMMAND_UUID)
        command = decode_command(data)
        await self._apply_command_state(command)
        return self._command_state

    async def set_throttle_profile(
        self,
        car_id: int,
        values: Sequence[int] | ThrottleProfile,
        *,
        response: bool = True,
    ) -> ThrottleProfile:
        """Write a 64-point throttle profile (four 20-byte packets) for a car (1..6)."""
        if not MIN_CAR_ID <= car_id <= MAX_CAR_ID:
            raise ProtocolError(f"car_id must be in {MIN_CAR_ID}..{MAX_CAR_ID}, got {car_id}")

        if isinstance(values, ThrottleProfile):
            if values.car_id != car_id:
                raise ProtocolError(
                    f"ThrottleProfile car_id ({values.car_id}) does not match car_id ({car_id})"
                )
            profile = values
        else:
            profile = ThrottleProfile.from_sequence(car_id=car_id, values=values)

        uuid = THROTTLE_PROFILE_UUIDS[car_id]
        client = self._require_characteristic(uuid)
        packets = encode_throttle_profile(profile.values)

        async with self._write_lock:
            for packet in packets:
                await client.write_gatt_char(uuid, packet, response=response)

        self._throttle_profiles[car_id - 1] = profile
        await self._dispatcher.emit(EventType.THROTTLE_PROFILE_CHANGED, profile)
        return profile

    async def read_track(self) -> TrackState:
        """Read the current Track characteristic value from the powerbase."""
        client = self._require_characteristic(TRACK_UUID)
        data = await client.read_gatt_char(TRACK_UUID)
        self._track_state = decode_track(data)
        await self._dispatcher.emit(EventType.TRACK_CHANGED, self._track_state)
        return self._track_state

    async def reset_practice_session(self) -> tuple[PracticeSessionCarState, ...]:
        """Reset all 6 cars in the practice session tracker and emit updates."""
        snapshots = self._practice.reset()
        for car_state in snapshots:
            await self._dispatcher.emit(EventType.PRACTICE_SESSION_CHANGED, car_state)
        return snapshots

    # ------------------------------------------------------------------
    # State properties
    # ------------------------------------------------------------------

    @property
    def is_connected(self) -> bool:
        return self._client is not None and bool(getattr(self._client, "is_connected", False))

    @property
    def connection_state(self) -> ConnectionState:
        return self._connection_state

    @property
    def gatt_characteristics(self) -> tuple[GattCharacteristicInfo, ...]:
        return tuple(self._gatt_characteristics)

    @property
    def car_id_state(self) -> CarIdState:
        return self._car_id_state

    @property
    def command_state(self) -> CommandState:
        return self._command_state

    @property
    def slot_states(self) -> tuple[SlotState, ...]:
        return tuple(tracker.snapshot() for tracker in self._slot_trackers)

    @property
    def throttle_state(self) -> ThrottleState | None:
        return self._throttle_tracker.current

    @property
    def throttle_profiles(self) -> tuple[ThrottleProfile, ...]:
        return tuple(self._throttle_profiles)

    @property
    def track_state(self) -> TrackState | None:
        return self._track_state

    @property
    def practice_session(self) -> tuple[PracticeSessionCarState, ...]:
        return self._practice.snapshots()

    # ------------------------------------------------------------------
    # Event subscription API
    # ------------------------------------------------------------------

    def add_listener(self, listener: ScalextricArcListener) -> Unsubscribe:
        """Register a ScalextricArcListener subclass instance."""
        return self._dispatcher.add_listener(listener)

    def remove_listener(self, listener: ScalextricArcListener) -> None:
        """Unregister a previously added ScalextricArcListener instance."""
        self._dispatcher.remove_listener(listener)

    def subscribe(self, event_type: EventType, callback: EventCallback[Any]) -> Unsubscribe:
        """Subscribe a sync or async callback to an EventType."""
        return self._dispatcher.subscribe(event_type, callback)

    def unsubscribe(self, event_type: EventType, callback: EventCallback[Any]) -> None:
        """Unsubscribe a callback from an EventType."""
        self._dispatcher.unsubscribe(event_type, callback)

    def on_connection_changed(self, callback: EventCallback[ConnectionState]) -> Unsubscribe:
        return self._dispatcher.subscribe(EventType.CONNECTION_CHANGED, callback)

    def on_disconnected(self, callback: EventCallback[DisconnectEvent]) -> Unsubscribe:
        return self._dispatcher.subscribe(EventType.DISCONNECTED, callback)

    def on_car_id_changed(self, callback: EventCallback[CarIdState]) -> Unsubscribe:
        return self._dispatcher.subscribe(EventType.CAR_ID_CHANGED, callback)

    def on_command_changed(self, callback: EventCallback[CommandState]) -> Unsubscribe:
        return self._dispatcher.subscribe(EventType.COMMAND_CHANGED, callback)

    def on_slot_changed(self, callback: EventCallback[SlotState]) -> Unsubscribe:
        return self._dispatcher.subscribe(EventType.SLOT_CHANGED, callback)

    def on_throttle_changed(self, callback: EventCallback[ThrottleState]) -> Unsubscribe:
        return self._dispatcher.subscribe(EventType.THROTTLE_CHANGED, callback)

    def on_throttle_profile_changed(self, callback: EventCallback[ThrottleProfile]) -> Unsubscribe:
        return self._dispatcher.subscribe(EventType.THROTTLE_PROFILE_CHANGED, callback)

    def on_track_changed(self, callback: EventCallback[TrackState]) -> Unsubscribe:
        return self._dispatcher.subscribe(EventType.TRACK_CHANGED, callback)

    def on_practice_session_changed(
        self, callback: EventCallback[PracticeSessionCarState]
    ) -> Unsubscribe:
        return self._dispatcher.subscribe(EventType.PRACTICE_SESSION_CHANGED, callback)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _require_client(self) -> Any:
        if not self.is_connected or self._client is None:
            raise NotConnectedError("Not connected to a Scalextric ARC powerbase.")
        return self._client

    def _require_characteristic(self, uuid: str) -> Any:
        client = self._require_client()
        if uuid.lower() not in self._available_uuids:
            raise CharacteristicNotFoundError(
                f"Characteristic {uuid} ({CHARACTERISTIC_NAMES.get(uuid, 'unknown')}) "
                "is not available on this device."
            )
        return client

    async def _set_connection_state(self, state: ConnectionState) -> None:
        self._connection_state = state
        await self._dispatcher.emit(EventType.CONNECTION_CHANGED, state)

    async def _apply_command_state(self, command: CommandState) -> None:
        self._command_state = command
        await self._dispatcher.emit(EventType.COMMAND_CHANGED, command)

        if command.command == CommandType.NO_POWER_TIMER_STOPPED:
            await self.reset_practice_session()

        ghosts = [car.ghost for car in command.cars]
        changed_ps = self._practice.update_ghost_flags(ghosts)
        for ps_state in changed_ps:
            await self._dispatcher.emit(EventType.PRACTICE_SESSION_CHANGED, ps_state)
