"""Stateless binary encoders and decoders for the Scalextric ARC BLE protocol."""

from __future__ import annotations

import struct
from collections.abc import Sequence

from .constants import (
    CAR_ID_PACKET_LENGTH,
    COMMAND_PACKET_LENGTH,
    MAX_BYTE_VALUE,
    MAX_CAR_ID,
    MIN_CAR_ID,
    NUM_CARS,
    SLOT_PACKET_LENGTH,
    THROTTLE_PACKET_LENGTH,
    THROTTLE_PROFILE_CHUNK_SIZE,
    THROTTLE_PROFILE_LENGTH,
    THROTTLE_PROFILE_PACKET_LENGTH,
    TRACK_PACKET_LENGTH,
)
from .exceptions import ProtocolError
from .models import (
    CarCommand,
    CarIdState,
    CarThrottle,
    CommandState,
    CommandType,
    ThrottleState,
    TrackState,
)


def encode_car_id(car_id: int) -> bytes:
    """Encode a 1-byte Car ID write payload."""
    if not 0 <= car_id <= MAX_BYTE_VALUE:
        raise ProtocolError(f"car_id must be in 0..{MAX_BYTE_VALUE}, got {car_id}")
    return bytes([car_id])


def decode_car_id(data: bytes | bytearray | memoryview) -> CarIdState:
    """Decode a 1-byte Car ID read payload."""
    if len(data) < CAR_ID_PACKET_LENGTH:
        raise ProtocolError(
            f"Car ID payload requires at least {CAR_ID_PACKET_LENGTH} byte, got {len(data)}"
        )
    return CarIdState(car_id=int(data[0]))


def encode_command(state: CommandState) -> bytes:
    """Encode a CommandState into a 20-byte Command characteristic payload."""
    buf = bytearray(COMMAND_PACKET_LENGTH)
    buf[0] = int(state.command)

    kers_mask = 0
    for i, car in enumerate(state.cars):
        buf[1 + i] = (
            (car.power_multiplier & 0x3F)
            | (0x40 if car.power_bit_six else 0)
            | (0x80 if car.ghost else 0)
        )
        buf[7 + i] = car.rumble & 0xFF
        buf[13 + i] = car.brake & 0xFF
        if car.kers:
            kers_mask |= 1 << i

    buf[19] = kers_mask
    return bytes(buf)


def decode_command(data: bytes | bytearray | memoryview) -> CommandState:
    """Decode a 20-byte Command characteristic payload into a CommandState."""
    if len(data) < COMMAND_PACKET_LENGTH:
        raise ProtocolError(
            f"Command payload requires at least {COMMAND_PACKET_LENGTH} bytes, got {len(data)}"
        )

    try:
        command = CommandType(data[0])
    except ValueError as exc:
        raise ProtocolError(f"Unknown CommandType byte: {data[0]}") from exc

    kers_mask = data[19]
    cars = tuple(
        CarCommand(
            power_multiplier=data[1 + i] & 0x3F,
            power_bit_six=bool(data[1 + i] & 0x40),
            ghost=bool(data[1 + i] & 0x80),
            rumble=data[7 + i],
            brake=data[13 + i],
            kers=bool(kers_mask & (1 << i)),
        )
        for i in range(NUM_CARS)
    )
    return CommandState(command=command, cars=cars)


def decode_slot_packet(
    data: bytes | bytearray | memoryview,
) -> tuple[int, int, int, int, int, int]:
    """Decode an 18-byte Slot notification payload.

    Returns:
        Tuple of (packet_sequence, car_id, timestamp_start_finish_1,
        timestamp_start_finish_2, timestamp_pitlane_1, timestamp_pitlane_2).
    """
    if len(data) < SLOT_PACKET_LENGTH:
        raise ProtocolError(
            f"Slot payload requires at least {SLOT_PACKET_LENGTH} bytes, got {len(data)}"
        )

    packet_seq, car_id, sf1, sf2, pit1, pit2 = struct.unpack_from("<BBIIII", data, 0)
    if not MIN_CAR_ID <= car_id <= MAX_CAR_ID:
        raise ProtocolError(
            f"Slot payload has invalid car_id {car_id}, expected {MIN_CAR_ID}..{MAX_CAR_ID}"
        )
    return packet_seq, car_id, sf1, sf2, pit1, pit2


def decode_throttle(data: bytes | bytearray | memoryview) -> ThrottleState:
    """Decode a 20-byte Throttle notification payload into a ThrottleState."""
    if len(data) < THROTTLE_PACKET_LENGTH:
        raise ProtocolError(
            f"Throttle payload requires at least {THROTTLE_PACKET_LENGTH} bytes, got {len(data)}"
        )

    packet_seq = data[0]
    (timestamp,) = struct.unpack_from("<I", data, 7)
    flags = data[11]
    is_digital = bool(flags & 0x01)
    pic_version = data[12]
    base_version = data[13]

    cars = tuple(
        CarThrottle(
            car_id=i + 1,
            value=data[1 + i] & 0x3F,
            brake_button=bool(data[1 + i] & 0x40),
            lane_change_button=bool(data[1 + i] & 0x80),
            lane_change_double_tapped=bool(flags & (1 << (i + 2))),
            controller_version=data[14 + i],
        )
        for i in range(NUM_CARS)
    )

    return ThrottleState(
        packet_sequence=packet_seq,
        pic_version=pic_version,
        base_version=base_version,
        is_digital=is_digital,
        cars=cars,
        timestamp=timestamp,
    )


def encode_throttle_profile(values: Sequence[int]) -> list[bytes]:
    """Encode 64 throttle profile values into four 20-byte BLE write packets.

    Each packet contains:
      - byte 0: chunk index (0..3)
      - bytes 1..16: 16 profile byte values
      - bytes 17..19: zero padding
    """
    if len(values) != THROTTLE_PROFILE_LENGTH:
        raise ProtocolError(
            f"Throttle profile requires exactly {THROTTLE_PROFILE_LENGTH} values, got {len(values)}"
        )

    packets: list[bytes] = []
    for chunk_idx in range(THROTTLE_PROFILE_LENGTH // THROTTLE_PROFILE_CHUNK_SIZE):
        buf = bytearray(THROTTLE_PROFILE_PACKET_LENGTH)
        buf[0] = chunk_idx
        start = chunk_idx * THROTTLE_PROFILE_CHUNK_SIZE
        for offset in range(THROTTLE_PROFILE_CHUNK_SIZE):
            val = values[start + offset]
            if not 0 <= val <= MAX_BYTE_VALUE:
                raise ProtocolError(
                    f"Throttle profile value at index {start + offset} must be in "
                    f"0..{MAX_BYTE_VALUE}, got {val}"
                )
            buf[1 + offset] = val
        packets.append(bytes(buf))

    return packets


def decode_track(data: bytes | bytearray | memoryview) -> TrackState:
    """Decode a 7-byte Track read/notification payload into a TrackState."""
    if len(data) < TRACK_PACKET_LENGTH:
        raise ProtocolError(
            f"Track payload requires at least {TRACK_PACKET_LENGTH} bytes, got {len(data)}"
        )

    packet_seq, track_1, track_2, timestamp = struct.unpack_from("<BBBI", data, 0)
    return TrackState(
        packet_sequence=packet_seq,
        track_1=track_1,
        track_2=track_2,
        timestamp=timestamp,
    )
