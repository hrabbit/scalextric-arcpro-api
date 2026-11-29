"""Pytest unit tests for ScalextricArcClient using a mocked BleakClient and BleakScanner."""

from __future__ import annotations

import asyncio
import struct
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from bleak.backends.device import BLEDevice

from scalextric_arcpro_api import (
    CAR_ID_UUID,
    COMMAND_UUID,
    MANUFACTURER_NAME_UUID,
    MODEL_NUMBER_UUID,
    SCALEXTRIC_ARC_DEVICE_NAME,
    SCALEXTRIC_ARC_SERVICE_UUID,
    SLOT_UUID,
    THROTTLE_PROFILE_1_UUID,
    THROTTLE_PROFILE_2_UUID,
    THROTTLE_UUID,
    TRACK_UUID,
    CarCommand,
    CarIdState,
    CommandState,
    CommandType,
    ConnectionState,
    ConnectionStateType,
    DeviceNotFoundError,
    DisconnectEvent,
    EventType,
    NotConnectedError,
    PracticeSessionCarState,
    ProtocolError,
    ScalextricArcClient,
    ScalextricArcListener,
    SlotState,
    ThrottleProfile,
    ThrottleState,
    TrackState,
    encode_command,
)
from scalextric_arcpro_api.exceptions import CharacteristicNotFoundError


@dataclass
class FakeCharacteristic:
    uuid: str
    properties: list[str]


@dataclass
class FakeService:
    characteristics: list[FakeCharacteristic]


@dataclass
class FakeAdvertisementData:
    local_name: str | None = None
    service_uuids: list[str] | None = None
    rssi: int | None = None
    tx_power: int | None = None
    manufacturer_data: dict[int, bytes] | None = None
    service_data: dict[str, bytes] | None = None


class FakeBleakClient:
    """In-memory stand-in for bleak.BleakClient."""

    def __init__(
        self,
        address: Any,
        *,
        disconnected_callback: Callable[[Any], None] | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.address = address
        self.disconnected_callback = disconnected_callback
        self.timeout = timeout
        self.is_connected = False
        self.writes: list[tuple[str, bytes, bool]] = []
        self.notify_handlers: dict[str, Callable[[Any, bytearray], Any]] = {}
        self.fail_stop_notify = False
        self.fail_disconnect = False
        self.fail_read_uuids: set[str] = set()
        self.fail_start_notify = False

        self.read_values: dict[str, bytes] = {
            MODEL_NUMBER_UUID: b"ARC PRO",
            MANUFACTURER_NAME_UUID: b"Scalextric",
            CAR_ID_UUID: b"\x02",
            COMMAND_UUID: encode_command(CommandState(command=CommandType.NO_POWER_TIMER_STOPPED)),
            TRACK_UUID: struct.pack("<BBBI", 1, 0, 0, 100),
        }
        self.services = [
            FakeService(
                characteristics=[
                    FakeCharacteristic(MODEL_NUMBER_UUID, ["read"]),
                    FakeCharacteristic(MANUFACTURER_NAME_UUID, ["read"]),
                    FakeCharacteristic(CAR_ID_UUID, ["read", "write"]),
                    FakeCharacteristic(COMMAND_UUID, ["read", "write"]),
                    FakeCharacteristic(SLOT_UUID, ["notify"]),
                    FakeCharacteristic(THROTTLE_UUID, ["notify"]),
                    FakeCharacteristic(TRACK_UUID, ["read", "notify"]),
                    FakeCharacteristic(THROTTLE_PROFILE_1_UUID, ["write"]),
                ]
            )
        ]

    async def connect(self) -> None:
        self.is_connected = True

    async def disconnect(self) -> None:
        self.is_connected = False
        if self.fail_disconnect:
            raise RuntimeError("disconnect failed")

    async def read_gatt_char(self, char: Any) -> bytearray:
        uuid = char.uuid.lower() if hasattr(char, "uuid") else str(char).lower()
        if uuid in self.fail_read_uuids:
            raise RuntimeError(f"read failed for {uuid}")
        return bytearray(self.read_values[uuid])

    async def write_gatt_char(self, uuid: str, data: bytes, response: bool = True) -> None:
        self.writes.append((uuid.lower(), bytes(data), response))

    async def start_notify(self, uuid: str, callback: Callable[[Any, bytearray], Any]) -> None:
        if self.fail_start_notify:
            raise RuntimeError("start_notify failed")
        self.notify_handlers[uuid.lower()] = callback

    async def stop_notify(self, uuid: str) -> None:
        if self.fail_stop_notify:
            raise RuntimeError("stop_notify failed")
        self.notify_handlers.pop(uuid.lower(), None)

    async def trigger_notify(self, uuid: str, payload: bytes) -> None:
        handler = self.notify_handlers[uuid.lower()]
        await handler(uuid, bytearray(payload))


class RecordingListener(ScalextricArcListener):
    def __init__(self) -> None:
        self.connections: list[ConnectionState] = []
        self.car_ids: list[CarIdState] = []
        self.slots: list[SlotState] = []
        self.throttles: list[ThrottleState] = []
        self.profiles: list[ThrottleProfile] = []
        self.tracks: list[TrackState] = []
        self.practice: list[PracticeSessionCarState] = []

    def on_connection_changed(self, state: ConnectionState) -> None:
        self.connections.append(state)

    def on_car_id_changed(self, state: CarIdState) -> None:
        self.car_ids.append(state)

    async def on_slot_changed(self, state: SlotState) -> None:
        self.slots.append(state)

    def on_throttle_changed(self, state: ThrottleState) -> None:
        self.throttles.append(state)

    def on_throttle_profile_changed(self, profile: ThrottleProfile) -> None:
        self.profiles.append(profile)

    async def on_track_changed(self, state: TrackState) -> None:
        self.tracks.append(state)

    def on_practice_session_changed(self, state: PracticeSessionCarState) -> None:
        self.practice.append(state)


class TestDiscovery:
    async def test_discover_matches_service_and_name(self) -> None:
        d_by_uuid = BLEDevice("11:22:33:44:55:66", None, {})
        d_by_name = BLEDevice("AA:BB:CC:DD:EE:FF", f" {SCALEXTRIC_ARC_DEVICE_NAME} ", {})
        d_other = BLEDevice("00:00:00:00:00:01", "Other Device", {})

        mock_result = {
            d_by_uuid.address: (
                d_by_uuid,
                FakeAdvertisementData(service_uuids=[SCALEXTRIC_ARC_SERVICE_UUID.upper()]),
            ),
            d_by_name.address: (
                d_by_name,
                FakeAdvertisementData(local_name=SCALEXTRIC_ARC_DEVICE_NAME, service_uuids=[]),
            ),
            d_other.address: (d_other, FakeAdvertisementData(service_uuids=["00001800-0000"])),
        }

        with patch(
            "scalextric_arcpro_api.client.BleakScanner.discover",
            new=AsyncMock(return_value=mock_result),
        ):
            found = await ScalextricArcClient.discover(timeout=2.0)

        assert [d.address for d in found] == [d_by_uuid.address, d_by_name.address]


class TestScalextricArcClient:
    async def test_full_lifecycle_actions_reads_and_events(self) -> None:
        fake_clients: list[FakeBleakClient] = []

        def factory(target: Any, **kwargs: Any) -> FakeBleakClient:
            c = FakeBleakClient(target, **kwargs)
            fake_clients.append(c)
            return c

        client = ScalextricArcClient(address="AA:BB:CC:DD:EE:FF", client_factory=factory)
        listener = RecordingListener()
        client.add_listener(listener)

        # Register all per-event convenience hooks + generic subscribe/unsubscribe
        conn_cb = lambda s: None  # noqa: E731
        car_cb = lambda s: None  # noqa: E731
        slot_cb = lambda s: None  # noqa: E731
        throttle_cb = lambda s: None  # noqa: E731
        profile_cb = lambda s: None  # noqa: E731
        track_cb = lambda s: None  # noqa: E731
        ps_cb = lambda s: None  # noqa: E731

        command_events: list[CommandState] = []
        unsubs = [
            client.on_connection_changed(conn_cb),
            client.on_car_id_changed(car_cb),
            client.on_command_changed(command_events.append),
            client.on_slot_changed(slot_cb),
            client.on_throttle_changed(throttle_cb),
            client.on_throttle_profile_changed(profile_cb),
            client.on_track_changed(track_cb),
            client.on_practice_session_changed(ps_cb),
        ]
        client.subscribe(EventType.CAR_ID_CHANGED, car_cb)
        client.unsubscribe(EventType.CAR_ID_CHANGED, car_cb)

        async with client:
            # Connecting again while connected is a no-op
            await client.connect()

            assert client.is_connected is True
            assert client.connection_state.state == ConnectionStateType.INITIALIZED
            assert client.connection_state.model_number == "ARC PRO"
            assert client.car_id_state.car_id == 2
            assert client.command_state.command == CommandType.NO_POWER_TIMER_STOPPED
            assert len(client.gatt_characteristics) == 8
            assert len(client.slot_states) == 6
            assert client.throttle_state is None
            assert len(client.throttle_profiles) == 6
            assert client.track_state is not None

            fake = fake_clients[0]

            # Read methods
            assert (await client.read_car_id()).car_id == 2
            assert (await client.read_command()).command == CommandType.NO_POWER_TIMER_STOPPED
            assert (await client.read_track()).timestamp == 100

            # Write Car ID
            car_id_state = await client.set_car_id(5)
            assert car_id_state.car_id == 5
            assert fake.writes[-1] == (CAR_ID_UUID, b"\x05", True)

            # Write Command with ghost car 2
            cmd = CommandState(command=CommandType.POWER_ON_RACING).with_car(
                2, CarCommand(power_multiplier=50, ghost=True, kers=True)
            )
            await client.send_command(cmd)
            assert fake.writes[-1][0] == COMMAND_UUID
            assert len(fake.writes[-1][1]) == 20
            assert client.practice_session[1].ghost_on is True
            assert command_events[-1] == cmd

            # Write Throttle Profile (both ThrottleProfile instance and raw sequence)
            fake.writes.clear()
            profile = ThrottleProfile.linear(1)
            await client.set_throttle_profile(1, profile)
            assert len(fake.writes) == 4
            assert all(u == THROTTLE_PROFILE_1_UUID and len(d) == 20 for u, d, _ in fake.writes)
            await client.set_throttle_profile(1, list(profile.values))

            # Validation errors on set_throttle_profile
            with pytest.raises(ProtocolError, match="car_id"):
                await client.set_throttle_profile(7, profile)
            with pytest.raises(ProtocolError, match="does not match"):
                await client.set_throttle_profile(2, ThrottleProfile.linear(1))
            # Missing characteristic (car 2 profile not in FakeBleakClient services)
            with pytest.raises(CharacteristicNotFoundError):
                await client.set_throttle_profile(2, ThrottleProfile.linear(2))

            # Simulate Slot notifications -> lap, speed trap, no-op packet, and malformed packet
            await fake.trigger_notify(SLOT_UUID, struct.pack("<BBIIII", 1, 1, 1000, 0, 0, 0))
            await fake.trigger_notify(SLOT_UUID, struct.pack("<BBIIII", 2, 1, 1550, 0, 0, 0))
            await fake.trigger_notify(SLOT_UUID, struct.pack("<BBIIII", 3, 1, 1550, 0, 1590, 0))
            await fake.trigger_notify(SLOT_UUID, struct.pack("<BBIIII", 4, 1, 1550, 0, 1590, 0))
            await fake.trigger_notify(SLOT_UUID, b"\x00\x01")  # malformed -> ignored
            assert len(listener.slots) == 4
            assert listener.slots[1].lap_time == 550
            assert client.practice_session[0].laps == 1
            assert client.practice_session[0].fastest_lap_time == 550
            assert client.practice_session[0].fastest_speed_trap == 40

            # Pitlane update for a car with no laps yet (record_speed_trap returns None)
            await fake.trigger_notify(SLOT_UUID, struct.pack("<BBIIII", 5, 3, 0, 0, 500, 0))

            # Simulate Throttle notification & malformed packet
            throttle_pkt = bytearray(20)
            throttle_pkt[0] = 3
            throttle_pkt[1] = 45
            throttle_pkt[14] = 10  # car 1 controller connected
            await fake.trigger_notify(THROTTLE_UUID, bytes(throttle_pkt))
            await fake.trigger_notify(THROTTLE_UUID, b"\x00")  # malformed -> ignored
            assert len(listener.throttles) == 1
            assert client.throttle_state is not None
            assert client.throttle_state.car(1).value == 45
            assert client.practice_session[0].controller_on is True

            # Simulate Track notification & malformed packet
            await fake.trigger_notify(TRACK_UUID, struct.pack("<BBBI", 5, 1, 0, 999))
            await fake.trigger_notify(TRACK_UUID, b"\x00")  # malformed -> ignored
            assert listener.tracks[-1].timestamp == 999

            # Reset practice session
            await client.reset_practice_session()
            assert client.practice_session[0].laps is None

        # Exited context manager -> disconnected
        assert client.is_connected is False
        assert client.connection_state.state == ConnectionStateType.DISABLED

        client.remove_listener(listener)
        for unsub in unsubs:
            unsub()

        with pytest.raises(NotConnectedError):
            await client.set_car_id(1)

    async def test_auto_discovery_paths(self) -> None:
        # No devices found
        client = ScalextricArcClient(client_factory=FakeBleakClient)
        with (
            patch.object(ScalextricArcClient, "discover_with_info", new=AsyncMock(return_value=[])),
            pytest.raises(DeviceNotFoundError),
        ):
            await client.connect()
        assert client.connection_state.state == ConnectionStateType.ENABLED

        # Single device found with full AdvertisementData
        adv_full = FakeAdvertisementData(
            local_name=" Scalextric ARC ",
            service_uuids=[SCALEXTRIC_ARC_SERVICE_UUID],
            rssi=-62,
            tx_power=4,
            manufacturer_data={0x004C: b"\x01\x02"},
            service_data={"00003b08": b"\xab\xcd"},
        )
        adv_empty = FakeAdvertisementData()
        dev1 = BLEDevice(
            "11:11:11:11:11:11",
            " Scalextric ARC ",
            {
                "path": "/org/bluez/hci0/dev_11",
                "props": {"Paired": False, "RSSI": -70, "NonScalar": object()},
            },
        )
        dev2 = BLEDevice("22:22:22:22:22:22", None, "non-dict-details")
        client_single = ScalextricArcClient(client_factory=FakeBleakClient)
        with patch.object(
            ScalextricArcClient,
            "discover_with_info",
            new=AsyncMock(return_value=[(dev1, adv_full)]),
        ):
            await client_single.connect()
        cs = client_single.connection_state
        assert cs.address == "11:11:11:11:11:11"
        assert cs.rssi == -62
        assert cs.device_properties["local_name"] == "Scalextric ARC"
        assert cs.device_properties["tx_power"] == 4
        assert cs.device_properties["manufacturer_data"] == {0x004C: "0102"}
        assert cs.device_properties["service_data"] == {"00003b08": "abcd"}
        assert cs.device_properties["path"] == "/org/bluez/hci0/dev_11"
        assert cs.device_properties["Paired"] is False
        assert "NonScalar" not in cs.device_properties
        await client_single.disconnect()

        # Multiple devices found (adv_empty exercises fallback RSSI from BlueZ props)
        client2 = ScalextricArcClient(client_factory=FakeBleakClient)
        with patch.object(
            ScalextricArcClient,
            "discover_with_info",
            new=AsyncMock(return_value=[(dev1, adv_empty), (dev2, adv_empty)]),
        ):
            await client2.connect()
        assert client2.connection_state.address == "11:11:11:11:11:11"
        assert client2.connection_state.name == "Scalextric ARC"
        assert client2.connection_state.rssi == -70
        await client2.disconnect()

        # Connecting directly with a BLEDevice whose name is None and non-dict details
        client3 = ScalextricArcClient(address=dev2, client_factory=FakeBleakClient)
        await client3.connect()
        assert client3.connection_state.name is None
        assert client3.connection_state.rssi is None
        await client3.disconnect()

        # Connecting with a BLEDevice whose dict details have no path and non-int RSSI
        dev3 = BLEDevice("33:33:33:33:33:33", "Scalextric ARC", {"props": {"RSSI": "bad"}})
        client4 = ScalextricArcClient(address=dev3, client_factory=FakeBleakClient)
        await client4.connect()
        assert client4.connection_state.rssi is None
        await client4.disconnect()

        # Connecting with a BLEDevice whose dict details have no props
        dev4 = BLEDevice("44:44:44:44:44:44", "Scalextric ARC", {"other": 1})
        client5 = ScalextricArcClient(address=dev4, client_factory=FakeBleakClient)
        await client5.connect()
        assert client5.connection_state.device_properties["address"] == "44:44:44:44:44:44"
        await client5.disconnect()

    async def test_initialization_edge_cases_and_errors(self) -> None:
        # Edge cases: empty read value, non-UTF8 bytes, read error, no notify characteristics
        def edge_factory(target: Any, **kwargs: Any) -> FakeBleakClient:
            fake = FakeBleakClient(target, **kwargs)
            fake.services = [
                FakeService(
                    characteristics=[
                        FakeCharacteristic(MANUFACTURER_NAME_UUID, ["read"]),  # empty bytes
                        FakeCharacteristic(MODEL_NUMBER_UUID, ["read"]),  # invalid UTF-8 >= 32
                        FakeCharacteristic(CAR_ID_UUID, ["read"]),  # raises read error
                        FakeCharacteristic(THROTTLE_PROFILE_2_UUID, ["write"]),  # write-only
                    ]
                )
            ]
            fake.read_values[MANUFACTURER_NAME_UUID] = b""
            fake.read_values[MODEL_NUMBER_UUID] = b"\xff\xfe"
            fake.fail_read_uuids.add(CAR_ID_UUID)
            return fake

        client = ScalextricArcClient(address="AA:BB", client_factory=edge_factory)
        await client.connect()
        assert client.connection_state.state == ConnectionStateType.INITIALIZED
        assert client.connection_state.model_number is None
        await client.disconnect()

        # Initialization failure disconnects and re-raises
        def failing_init_factory(target: Any, **kwargs: Any) -> FakeBleakClient:
            fake = FakeBleakClient(target, **kwargs)
            fake.fail_start_notify = True
            return fake

        client_fail = ScalextricArcClient(address="AA:BB", client_factory=failing_init_factory)
        with pytest.raises(RuntimeError, match="start_notify failed"):
            await client_fail.connect()
        assert client_fail.is_connected is False

    async def test_disconnect_errors_and_unexpected_disconnect(self) -> None:
        fake_holder: list[FakeBleakClient] = []

        def factory(target: Any, **kwargs: Any) -> FakeBleakClient:
            fake = FakeBleakClient(target, **kwargs)
            fake.fail_stop_notify = True
            fake.fail_disconnect = True
            fake_holder.append(fake)
            return fake

        client = ScalextricArcClient(address="AA:BB", client_factory=factory)
        disconnect_events: list[DisconnectEvent] = []
        unsub_disc = client.on_disconnected(disconnect_events.append)

        # Disconnecting when never connected does not emit a disconnect event
        await client.disconnect()
        assert disconnect_events == []

        await client.connect()
        fake = fake_holder[0]

        # Simulate unexpected disconnect while loop is running
        assert fake.disconnected_callback is not None
        fake.disconnected_callback(fake)
        await asyncio.sleep(0)
        assert client.connection_state.state == ConnectionStateType.ENABLED
        assert client.is_connected is False
        assert len(disconnect_events) == 1
        assert disconnect_events[0].unexpected is True
        assert disconnect_events[0].address == "AA:BB"
        assert disconnect_events[0].state.state == ConnectionStateType.ENABLED

        # Intentional disconnect emits DisconnectEvent(unexpected=False) and suppresses BLE callback
        await client.connect()
        fake2 = fake_holder[1]
        await client.disconnect()
        assert client.connection_state.state == ConnectionStateType.DISABLED
        assert len(disconnect_events) == 2
        assert disconnect_events[1].unexpected is False
        assert disconnect_events[1].address == "AA:BB"
        assert disconnect_events[1].state.state == ConnectionStateType.DISABLED

        assert fake2.disconnected_callback is not None
        fake2.disconnected_callback(fake2)
        assert client.connection_state.state == ConnectionStateType.DISABLED
        assert len(disconnect_events) == 2
        unsub_disc()

    def test_unexpected_disconnect_without_running_loop(self) -> None:
        client = ScalextricArcClient(address="AA:BB", client_factory=FakeBleakClient)
        client._on_ble_disconnected(None)
        assert client.connection_state.state == ConnectionStateType.ENABLED
