"""Pytest unit tests for scalextric_arcpro_api data models and validation."""

from __future__ import annotations

import pytest

from scalextric_arcpro_api import (
    CarCommand,
    CommandState,
    CommandType,
    PracticeSessionCarState,
    PracticeSessionLap,
    ProtocolError,
    SlotState,
    ThrottleProfile,
    ThrottleState,
    decode_throttle,
)


class TestCarCommand:
    def test_valid_bounds(self) -> None:
        c = CarCommand(power_multiplier=63, rumble=255, brake=255)
        assert c.power_multiplier == 63
        assert c.rumble == 255
        assert c.brake == 255

    @pytest.mark.parametrize("power", [-1, 64])
    def test_invalid_power_multiplier(self, power: int) -> None:
        with pytest.raises(ProtocolError, match="power_multiplier"):
            CarCommand(power_multiplier=power)

    @pytest.mark.parametrize("rumble", [-1, 256])
    def test_invalid_rumble(self, rumble: int) -> None:
        with pytest.raises(ProtocolError, match="rumble"):
            CarCommand(rumble=rumble)

    @pytest.mark.parametrize("brake", [-1, 256])
    def test_invalid_brake(self, brake: int) -> None:
        with pytest.raises(ProtocolError, match="brake"):
            CarCommand(brake=brake)


class TestCommandState:
    def test_invalid_cars_length(self) -> None:
        with pytest.raises(ProtocolError, match="exactly 6 cars"):
            CommandState(cars=(CarCommand(),))

    def test_car_and_with_car(self) -> None:
        cmd = CommandState(command=CommandType.POWER_ON_RACING)
        updated = cmd.with_car(3, CarCommand(power_multiplier=40, ghost=True))
        assert updated.car(3).power_multiplier == 40
        assert updated.car(3).ghost is True
        assert cmd.car(3).power_multiplier == 0

    @pytest.mark.parametrize("bad_id", [0, 7])
    def test_car_invalid_id(self, bad_id: int) -> None:
        cmd = CommandState()
        with pytest.raises(ProtocolError, match="car_id"):
            cmd.car(bad_id)

    @pytest.mark.parametrize("bad_id", [0, 7])
    def test_with_car_invalid_id(self, bad_id: int) -> None:
        cmd = CommandState()
        with pytest.raises(ProtocolError, match="car_id"):
            cmd.with_car(bad_id, CarCommand())


class TestSlotAndThrottleModels:
    def test_slot_lap_time_seconds_none_and_value(self) -> None:
        assert SlotState(car_id=1).lap_time_seconds is None
        assert SlotState(car_id=1, lap_time=432).lap_time_seconds == pytest.approx(4.32)

    @pytest.mark.parametrize("bad_id", [0, 7])
    def test_throttle_state_invalid_car_id(self, bad_id: int) -> None:
        state: ThrottleState = decode_throttle(bytes(20))
        with pytest.raises(ProtocolError, match="car_id"):
            state.car(bad_id)


class TestThrottleProfileModel:
    @pytest.mark.parametrize("bad_id", [0, 7])
    def test_invalid_car_id(self, bad_id: int) -> None:
        with pytest.raises(ProtocolError, match="car_id"):
            ThrottleProfile(car_id=bad_id, values=tuple(range(64)))

    def test_invalid_length(self) -> None:
        with pytest.raises(ProtocolError, match="exactly 64"):
            ThrottleProfile(car_id=1, values=(0, 1, 2))

    @pytest.mark.parametrize("bad_val", [-1, 256])
    def test_invalid_value(self, bad_val: int) -> None:
        vals = [0] * 64
        vals[10] = bad_val
        with pytest.raises(ProtocolError, match="index 10"):
            ThrottleProfile.from_sequence(car_id=1, values=vals)


class TestPracticeModels:
    def test_lap_time_seconds(self) -> None:
        assert PracticeSessionLap(lap=0).lap_time_seconds is None
        assert PracticeSessionLap(lap=1, lap_time=525).lap_time_seconds == pytest.approx(5.25)

    def test_fastest_lap_time_seconds(self) -> None:
        assert PracticeSessionCarState(car_id=1).fastest_lap_time_seconds is None
        assert PracticeSessionCarState(
            car_id=1, fastest_lap_time=410
        ).fastest_lap_time_seconds == pytest.approx(4.10)
