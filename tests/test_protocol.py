"""Pytest unit tests for stateless protocol encoders and decoders."""

from __future__ import annotations

import struct

import pytest

from scalextric_arcpro_api import (
    CarCommand,
    CommandState,
    CommandType,
    ProtocolError,
    ThrottleProfile,
    decode_car_id,
    decode_command,
    decode_slot_packet,
    decode_throttle,
    decode_track,
    encode_car_id,
    encode_command,
    encode_throttle_profile,
)


class TestCarIdCodec:
    def test_roundtrip(self) -> None:
        encoded = encode_car_id(4)
        assert encoded == b"\x04"
        assert decode_car_id(encoded).car_id == 4

    @pytest.mark.parametrize("bad_id", [-1, 256])
    def test_invalid_car_id_encode(self, bad_id: int) -> None:
        with pytest.raises(ProtocolError):
            encode_car_id(bad_id)

    def test_empty_decode(self) -> None:
        with pytest.raises(ProtocolError):
            decode_car_id(b"")


class TestCommandCodec:
    def test_encode_decode_all_fields(self) -> None:
        cars = (
            CarCommand(
                power_multiplier=63,
                power_bit_six=True,
                ghost=True,
                rumble=10,
                brake=20,
                kers=True,
            ),
            CarCommand(
                power_multiplier=32,
                power_bit_six=False,
                ghost=True,
                rumble=11,
                brake=21,
                kers=False,
            ),
            CarCommand(
                power_multiplier=15,
                power_bit_six=True,
                ghost=False,
                rumble=12,
                brake=22,
                kers=True,
            ),
            CarCommand(
                power_multiplier=0,
                power_bit_six=False,
                ghost=False,
                rumble=13,
                brake=23,
                kers=False,
            ),
            CarCommand(
                power_multiplier=42,
                power_bit_six=True,
                ghost=True,
                rumble=14,
                brake=24,
                kers=True,
            ),
            CarCommand(
                power_multiplier=7,
                power_bit_six=False,
                ghost=False,
                rumble=255,
                brake=255,
                kers=True,
            ),
        )
        cmd = CommandState(command=CommandType.POWER_ON_RACING, cars=cars)
        raw = encode_command(cmd)
        assert len(raw) == 20

        # Verify exact bit layout from BluezMonitorService.cs
        assert raw[0] == 3
        assert raw[1] == 63 + 64 + 128
        assert raw[2] == 32 + 128
        assert raw[3] == 15 + 64
        assert raw[4] == 0
        assert raw[5] == 42 + 64 + 128
        assert raw[6] == 7
        assert list(raw[7:13]) == [10, 11, 12, 13, 14, 255]
        assert list(raw[13:19]) == [20, 21, 22, 23, 24, 255]
        # KERS bits: cars 1, 3, 5, 6 => 1 + 4 + 16 + 32 = 53
        assert raw[19] == 0b00110101

        assert decode_command(raw) == cmd

    def test_decode_short_payload_raises(self) -> None:
        with pytest.raises(ProtocolError):
            decode_command(b"\x00" * 19)

    def test_decode_unknown_command_type_raises(self) -> None:
        with pytest.raises(ProtocolError):
            decode_command(bytes([99]) + b"\x00" * 19)


class TestSlotCodec:
    def test_decode_slot_packet(self) -> None:
        payload = struct.pack("<BBIIII", 42, 3, 1000, 1500, 1050, 1545)
        assert decode_slot_packet(payload) == (42, 3, 1000, 1500, 1050, 1545)

    def test_short_payload_raises(self) -> None:
        with pytest.raises(ProtocolError):
            decode_slot_packet(b"\x00" * 17)

    @pytest.mark.parametrize("bad_car_id", [0, 7])
    def test_invalid_car_id_raises(self, bad_car_id: int) -> None:
        payload = struct.pack("<BBIIII", 1, bad_car_id, 0, 0, 0, 0)
        with pytest.raises(ProtocolError):
            decode_slot_packet(payload)


class TestThrottleCodec:
    def test_decode_throttle(self) -> None:
        buf = bytearray(20)
        buf[0] = 9  # packet_sequence
        buf[1] = 63 | 0x40 | 0x80  # car 1: throttle=63, brake=True, lc=True
        buf[2] = 20 | 0x40  # car 2: throttle=20, brake=True, lc=False
        buf[3] = 10 | 0x80  # car 3: throttle=10, brake=False, lc=True
        buf[4] = 5
        buf[5] = 0
        buf[6] = 1
        struct.pack_into("<I", buf, 7, 0x01020304)
        # flags: is_digital=True (bit 0), double_tap car 1 (bit 2), car 4 (bit 5), car 6 (bit 7)
        buf[11] = 0b10100101
        buf[12] = 12  # pic_version
        buf[13] = 34  # base_version
        buf[14:20] = bytes([1, 2, 255, 4, 255, 6])

        state = decode_throttle(buf)
        assert state.packet_sequence == 9
        assert state.timestamp == 0x01020304
        assert state.is_digital is True
        assert state.pic_version == 12
        assert state.base_version == 34

        c1 = state.car(1)
        assert c1.value == 63
        assert c1.brake_button is True
        assert c1.lane_change_button is True
        assert c1.lane_change_double_tapped is True
        assert c1.controller_version == 1
        assert c1.is_connected is True

        c3 = state.car(3)
        assert c3.value == 10
        assert c3.brake_button is False
        assert c3.lane_change_button is True
        assert c3.lane_change_double_tapped is False
        assert c3.is_connected is False

        assert state.car(4).lane_change_double_tapped is True
        assert state.car(5).lane_change_double_tapped is False
        assert state.car(6).lane_change_double_tapped is True

    def test_short_payload_raises(self) -> None:
        with pytest.raises(ProtocolError):
            decode_throttle(b"\x00" * 19)


class TestThrottleProfileCodec:
    def test_linear_profile_and_chunking(self) -> None:
        profile = ThrottleProfile.linear(car_id=2)
        assert len(profile.values) == 64
        assert profile.values[0] == 3
        assert profile.values[63] == 255

        packets = encode_throttle_profile(profile.values)
        assert len(packets) == 4
        for idx, pkt in enumerate(packets):
            assert len(pkt) == 20
            assert pkt[0] == idx
            assert list(pkt[1:17]) == list(profile.values[idx * 16 : (idx + 1) * 16])
            assert pkt[17:20] == b"\x00\x00\x00"

    def test_invalid_length_raises(self) -> None:
        with pytest.raises(ProtocolError):
            encode_throttle_profile([0] * 63)

    @pytest.mark.parametrize("bad_val", [-1, 256])
    def test_invalid_value_raises(self, bad_val: int) -> None:
        vals = [0] * 64
        vals[20] = bad_val
        with pytest.raises(ProtocolError):
            encode_throttle_profile(vals)


class TestTrackCodec:
    def test_decode_track(self) -> None:
        payload = struct.pack("<BBBI", 7, 1, 2, 987654)
        state = decode_track(payload)
        assert state.packet_sequence == 7
        assert state.track_1 == 1
        assert state.track_2 == 2
        assert state.timestamp == 987654

    def test_short_payload_raises(self) -> None:
        with pytest.raises(ProtocolError):
            decode_track(b"\x00" * 6)
