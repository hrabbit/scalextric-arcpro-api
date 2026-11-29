"""Practice session state tracker ported from PracticeSessionState.cs."""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field

from .constants import (
    MAX_BYTE_VALUE,
    MAX_CAR_ID,
    MIN_CAR_ID,
    NUM_CARS,
    PRACTICE_SESSION_MAX_LATEST_LAPS,
)
from .models import PracticeSessionCarState, PracticeSessionLap


@dataclass
class _MutableCarSession:
    car_id: int
    controller_on: bool = False
    ghost_on: bool = False
    controller_or_ghost_on: bool = False
    laps: int | None = None
    fastest_lap_time: int | None = None
    fastest_speed_trap: int | None = None
    analog_pitstop: bool = False
    latest_laps: deque[PracticeSessionLap] = field(
        default_factory=lambda: deque(maxlen=PRACTICE_SESSION_MAX_LATEST_LAPS)
    )

    def to_state(self) -> PracticeSessionCarState:
        # Reference orders latest laps descending by lap number
        ordered = tuple(sorted(self.latest_laps, key=lambda x: x.lap, reverse=True))
        return PracticeSessionCarState(
            car_id=self.car_id,
            controller_on=self.controller_on,
            ghost_on=self.ghost_on,
            controller_or_ghost_on=self.controller_or_ghost_on,
            laps=self.laps,
            fastest_lap_time=self.fastest_lap_time,
            fastest_speed_trap=self.fastest_speed_trap,
            analog_pitstop=self.analog_pitstop,
            latest_laps=ordered,
        )


class PracticeSessionTracker:
    """Tracks per-car laps, fastest lap, speed trap, pitstop, and active controller/ghost status."""

    def __init__(self) -> None:
        self._cars: list[_MutableCarSession] = [
            _MutableCarSession(car_id=i + 1) for i in range(NUM_CARS)
        ]

    def _get(self, car_id: int) -> _MutableCarSession | None:
        if MIN_CAR_ID <= car_id <= MAX_CAR_ID:
            return self._cars[car_id - 1]
        return None

    def snapshots(self) -> tuple[PracticeSessionCarState, ...]:
        """Return immutable snapshots for all 6 cars."""
        return tuple(car.to_state() for car in self._cars)

    def snapshot(self, car_id: int) -> PracticeSessionCarState:
        """Return an immutable snapshot for a single car (1..6)."""
        car = self._get(car_id)
        if car is None:
            raise ValueError(f"car_id must be in {MIN_CAR_ID}..{MAX_CAR_ID}, got {car_id}")
        return car.to_state()

    def reset(self) -> tuple[PracticeSessionCarState, ...]:
        """Reset all 6 cars and return their reset snapshots."""
        self._cars = [_MutableCarSession(car_id=i + 1) for i in range(NUM_CARS)]
        return self.snapshots()

    def record_lap_time(self, car_id: int, lap_time: int | None) -> PracticeSessionCarState | None:
        """Record a start/finish crossing for a car and return its updated state."""
        car = self._get(car_id)
        if car is None:
            return None

        car.analog_pitstop = True

        if car.laps is None or lap_time is None:
            car.laps = 0
        else:
            car.laps += 1

        if lap_time is not None and (
            car.fastest_lap_time is None or car.fastest_lap_time > lap_time
        ):
            car.fastest_lap_time = lap_time

        car.latest_laps.append(PracticeSessionLap(lap=car.laps, lap_time=lap_time))
        return car.to_state()

    def record_speed_trap(
        self, car_id: int, speed_trap: int | None
    ) -> PracticeSessionCarState | None:
        """Record a pitlane/speed-trap crossing for a car and return its updated state."""
        car = self._get(car_id)
        if car is None or len(car.latest_laps) == 0:
            return None

        car.analog_pitstop = False

        if speed_trap is not None and (
            car.fastest_speed_trap is None or car.fastest_speed_trap > speed_trap
        ):
            car.fastest_speed_trap = speed_trap

        latest = car.latest_laps[-1]
        car.latest_laps[-1] = PracticeSessionLap(
            lap=latest.lap,
            lap_time=latest.lap_time,
            speed_trap=speed_trap,
        )
        return car.to_state()

    def update_controller_versions(
        self,
        controller_versions: Sequence[int],
        is_digital: bool,
    ) -> list[PracticeSessionCarState]:
        """Update controller-on status for all 6 cars; returns states whose active flag changed."""
        changed: list[PracticeSessionCarState] = []
        for idx, version in enumerate(controller_versions[:NUM_CARS]):
            car = self._cars[idx]
            car.controller_on = version < MAX_BYTE_VALUE and (car.car_id <= 2 or is_digital)
            active = car.controller_on or car.ghost_on
            if car.controller_or_ghost_on != active:
                car.controller_or_ghost_on = active
                changed.append(car.to_state())
        return changed

    def update_ghost_flags(self, ghosts: Sequence[bool]) -> list[PracticeSessionCarState]:
        """Update ghost-on status for all 6 cars; returns states whose active flag changed."""
        changed: list[PracticeSessionCarState] = []
        for idx, ghost in enumerate(ghosts[:NUM_CARS]):
            car = self._cars[idx]
            car.ghost_on = ghost
            active = car.controller_on or car.ghost_on
            if car.controller_or_ghost_on != active:
                car.controller_or_ghost_on = active
                changed.append(car.to_state())
        return changed
