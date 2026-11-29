"""Typed data models and enums for the Scalextric ARC BLE protocol."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import Any

from .constants import (
    MAX_BYTE_VALUE,
    MAX_CAR_ID,
    MAX_POWER_MULTIPLIER,
    MIN_CAR_ID,
    NUM_CARS,
    THROTTLE_PROFILE_LENGTH,
    TIMESTAMP_TICKS_PER_SECOND,
)
from .exceptions import ProtocolError


class CommandType(IntEnum):
    """Powerbase race/power state command codes."""

    NO_POWER_TIMER_STOPPED = 0
    NO_POWER_TIMER_TICKING = 1
    POWER_ON_RACE_TRIGGER = 2
    POWER_ON_RACING = 3
    POWER_ON_TIMER_HALT = 4
    NO_POWER_REBOOT_PIC18 = 5


class ConnectionStateType(str, Enum):
    """Lifecycle states of the BLE connection to a Scalextric ARC powerbase."""

    DISABLED = "Disabled"
    ENABLED = "Enabled"
    DISCOVERING = "Discovering"
    CONNECTED = "Connected"
    INITIALIZED = "Initialized"


@dataclass(frozen=True, slots=True)
class CarIdState:
    """State of the Car ID programming characteristic."""

    car_id: int = 0


@dataclass(frozen=True, slots=True)
class CarCommand:
    """Per-car parameters within a 20-byte Command characteristic payload."""

    power_multiplier: int = 0
    power_bit_six: bool = False
    ghost: bool = False
    rumble: int = 0
    brake: int = 0
    kers: bool = False

    def __post_init__(self) -> None:
        if not 0 <= self.power_multiplier <= MAX_POWER_MULTIPLIER:
            raise ProtocolError(
                f"power_multiplier must be in 0..{MAX_POWER_MULTIPLIER}, "
                f"got {self.power_multiplier}"
            )
        if not 0 <= self.rumble <= MAX_BYTE_VALUE:
            raise ProtocolError(f"rumble must be in 0..{MAX_BYTE_VALUE}, got {self.rumble}")
        if not 0 <= self.brake <= MAX_BYTE_VALUE:
            raise ProtocolError(f"brake must be in 0..{MAX_BYTE_VALUE}, got {self.brake}")


@dataclass(frozen=True, slots=True)
class CommandState:
    """Full Command characteristic state covering the powerbase command and all 6 cars."""

    command: CommandType = CommandType.NO_POWER_TIMER_STOPPED
    cars: tuple[CarCommand, ...] = field(
        default_factory=lambda: tuple(CarCommand() for _ in range(NUM_CARS))
    )

    def __post_init__(self) -> None:
        if len(self.cars) != NUM_CARS:
            raise ProtocolError(
                f"CommandState requires exactly {NUM_CARS} cars, got {len(self.cars)}"
            )

    def car(self, car_id: int) -> CarCommand:
        """Return the CarCommand for a 1-based car_id (1..6)."""
        if not MIN_CAR_ID <= car_id <= MAX_CAR_ID:
            raise ProtocolError(f"car_id must be in {MIN_CAR_ID}..{MAX_CAR_ID}, got {car_id}")
        return self.cars[car_id - 1]

    def with_car(self, car_id: int, car_command: CarCommand) -> CommandState:
        """Return a new CommandState with a single car's command replaced."""
        if not MIN_CAR_ID <= car_id <= MAX_CAR_ID:
            raise ProtocolError(f"car_id must be in {MIN_CAR_ID}..{MAX_CAR_ID}, got {car_id}")
        updated = list(self.cars)
        updated[car_id - 1] = car_command
        return CommandState(command=self.command, cars=tuple(updated))


@dataclass(frozen=True, slots=True)
class GattCharacteristicInfo:
    """Metadata and initial value of a discovered GATT characteristic."""

    uuid: str
    name: str | None = None
    value: str | None = None
    raw_value: bytes | None = None
    length: int | None = None
    properties: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ConnectionState:
    """Snapshot of the BLE connection state and discovered device properties."""

    state: ConnectionStateType = ConnectionStateType.DISABLED
    address: str | None = None
    name: str | None = None
    model_number: str | None = None
    rssi: int | None = None
    device_properties: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DisconnectEvent:
    """Event emitted when the BLE connection to the powerbase ends."""

    address: str | None
    unexpected: bool
    state: ConnectionState


@dataclass(frozen=True, slots=True)
class SlotState:
    """Snapshot of a single car's slot/lap/pitlane timing state."""

    car_id: int
    packet_sequence: int | None = None
    timestamp_start_finish_1: int = 0
    timestamp_start_finish_2: int = 0
    timestamp_pitlane_1: int = 0
    timestamp_pitlane_2: int = 0
    start_finish_pitlane_interval_1: int | None = None
    start_finish_pitlane_interval_2: int | None = None
    lap_time: int | None = None
    speed_trap: int | None = None
    refresh_rate_ms: int | None = None

    @property
    def lap_time_seconds(self) -> float | None:
        """Lap time converted from 10ms ticks to seconds."""
        if self.lap_time is None:
            return None
        return self.lap_time / TIMESTAMP_TICKS_PER_SECOND


@dataclass(frozen=True, slots=True)
class CarThrottle:
    """Per-car controller state decoded from a Throttle notification."""

    car_id: int
    value: int
    brake_button: bool
    lane_change_button: bool
    lane_change_double_tapped: bool
    controller_version: int

    @property
    def is_connected(self) -> bool:
        """True if a controller is connected (controller_version < 255)."""
        return self.controller_version < MAX_BYTE_VALUE


@dataclass(frozen=True, slots=True)
class ThrottleState:
    """Snapshot of the Throttle characteristic notification."""

    packet_sequence: int
    pic_version: int
    base_version: int
    is_digital: bool
    cars: tuple[CarThrottle, ...]
    timestamp: int
    timestamp_interval: int | None = None
    refresh_rate_ms: int | None = None

    def car(self, car_id: int) -> CarThrottle:
        """Return the CarThrottle for a 1-based car_id (1..6)."""
        if not MIN_CAR_ID <= car_id <= MAX_CAR_ID:
            raise ProtocolError(f"car_id must be in {MIN_CAR_ID}..{MAX_CAR_ID}, got {car_id}")
        return self.cars[car_id - 1]


@dataclass(frozen=True, slots=True)
class ThrottleProfile:
    """64-point throttle curve profile for a single car (1..6)."""

    car_id: int
    values: tuple[int, ...]

    def __post_init__(self) -> None:
        if not MIN_CAR_ID <= self.car_id <= MAX_CAR_ID:
            raise ProtocolError(f"car_id must be in {MIN_CAR_ID}..{MAX_CAR_ID}, got {self.car_id}")
        if len(self.values) != THROTTLE_PROFILE_LENGTH:
            raise ProtocolError(
                f"ThrottleProfile requires exactly {THROTTLE_PROFILE_LENGTH} values, "
                f"got {len(self.values)}"
            )
        for idx, val in enumerate(self.values):
            if not 0 <= val <= MAX_BYTE_VALUE:
                raise ProtocolError(
                    f"ThrottleProfile value at index {idx} must be in "
                    f"0..{MAX_BYTE_VALUE}, got {val}"
                )

    @classmethod
    def linear(cls, car_id: int) -> ThrottleProfile:
        """Create the default linear throttle profile matching the reference implementation."""
        values = tuple(
            256 * (v + 1) // THROTTLE_PROFILE_LENGTH - 1 for v in range(THROTTLE_PROFILE_LENGTH)
        )
        return cls(car_id=car_id, values=values)

    @classmethod
    def from_sequence(cls, car_id: int, values: Sequence[int]) -> ThrottleProfile:
        """Create a ThrottleProfile from any sequence of 64 integer byte values."""
        return cls(car_id=car_id, values=tuple(values))


@dataclass(frozen=True, slots=True)
class TrackState:
    """Snapshot of the Track characteristic (power/short-circuit/track status)."""

    packet_sequence: int
    track_1: int
    track_2: int
    timestamp: int


@dataclass(frozen=True, slots=True)
class PracticeSessionLap:
    """Single recorded lap within a practice session."""

    lap: int
    lap_time: int | None = None
    speed_trap: int | None = None

    @property
    def lap_time_seconds(self) -> float | None:
        """Lap time converted from 10ms ticks to seconds."""
        if self.lap_time is None:
            return None
        return self.lap_time / TIMESTAMP_TICKS_PER_SECOND


@dataclass(frozen=True, slots=True)
class PracticeSessionCarState:
    """Aggregated practice session telemetry for a single car (1..6)."""

    car_id: int
    controller_on: bool = False
    ghost_on: bool = False
    controller_or_ghost_on: bool = False
    laps: int | None = None
    fastest_lap_time: int | None = None
    fastest_speed_trap: int | None = None
    analog_pitstop: bool = False
    latest_laps: tuple[PracticeSessionLap, ...] = ()

    @property
    def fastest_lap_time_seconds(self) -> float | None:
        """Fastest lap time converted from 10ms ticks to seconds."""
        if self.fastest_lap_time is None:
            return None
        return self.fastest_lap_time / TIMESTAMP_TICKS_PER_SECOND
