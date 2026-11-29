"""Stateful trackers for Slot and Throttle timing calculations."""

from __future__ import annotations

import time
from collections.abc import Callable

from .models import SlotState, ThrottleState


class SlotTracker:
    """Tracks historical timestamps for a single car to compute lap times and speed traps.

    Ports the exact calculation rules from ``SlotState`` in the reference implementation.
    """

    def __init__(self, car_id: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._car_id = car_id
        self._clock = clock
        self._packet_sequence: int | None = None
        self._sf1: int = 0
        self._sf1_prev: int | None = None
        self._sf2: int = 0
        self._sf2_prev: int | None = None
        self._pit1: int = 0
        self._pit2: int = 0
        self._refresh_last: float | None = None
        self._refresh_prev: float | None = None

    def reset(self) -> None:
        """Reset all tracked timestamps to initial state."""
        self._packet_sequence = None
        self._sf1 = 0
        self._sf1_prev = None
        self._sf2 = 0
        self._sf2_prev = None
        self._pit1 = 0
        self._pit2 = 0
        self._refresh_last = None
        self._refresh_prev = None

    @property
    def start_finish_pitlane_interval_1(self) -> int | None:
        if self._sf1 > 0 and self._pit1 > 0 and self._sf1 < self._pit1:
            return self._pit1 - self._sf1
        return None

    @property
    def start_finish_pitlane_interval_2(self) -> int | None:
        if self._sf2 > 0 and self._pit2 > 0 and self._sf2 < self._pit2:
            return self._pit2 - self._sf2
        return None

    @property
    def lap_time(self) -> int | None:
        lane = 0
        last: int | None = None

        if self._sf1 > 0 and self._sf2 > 0:
            if self._sf1 > self._sf2:
                lane = 1
                last = self._sf1
            else:
                lane = 2
                last = self._sf2
        elif self._sf1 > 0:
            lane = 1
            last = self._sf1
        elif self._sf2 > 0:
            lane = 2
            last = self._sf2

        previous: int | None = None
        if lane == 1:
            if self._sf1_prev is not None and self._sf2 > 0:
                previous = max(self._sf1_prev, self._sf2)
            elif self._sf1_prev is not None:
                previous = self._sf1_prev
            elif self._sf2 > 0:
                previous = self._sf2
        elif lane == 2:
            if self._sf2_prev is not None and self._sf1 > 0:
                previous = max(self._sf2_prev, self._sf1)
            elif self._sf2_prev is not None:
                previous = self._sf2_prev
            elif self._sf1 > 0:
                previous = self._sf1

        if last is not None and previous is not None:
            return last - previous
        return None

    @property
    def speed_trap(self) -> int | None:
        lane = 0
        end: int | None = None

        if self._pit1 > 0 and self._pit2 > 0:
            if self._pit1 > self._pit2:
                lane = 1
                end = self._pit1
            else:
                lane = 2
                end = self._pit2
        elif self._pit1 > 0:
            lane = 1
            end = self._pit1
        elif self._pit2 > 0:
            lane = 2
            end = self._pit2

        if end is not None:
            if lane == 1 and self._sf1 > 0:
                return end - self._sf1
            if lane == 2 and self._sf2 > 0:
                return end - self._sf2
        return None

    @property
    def refresh_rate_ms(self) -> int | None:
        if self._refresh_last is not None and self._refresh_prev is not None:
            return round((self._refresh_last - self._refresh_prev) * 1000)
        return None

    def snapshot(self) -> SlotState:
        """Return an immutable SlotState snapshot of the current values."""
        return SlotState(
            car_id=self._car_id,
            packet_sequence=self._packet_sequence,
            timestamp_start_finish_1=self._sf1,
            timestamp_start_finish_2=self._sf2,
            timestamp_pitlane_1=self._pit1,
            timestamp_pitlane_2=self._pit2,
            start_finish_pitlane_interval_1=self.start_finish_pitlane_interval_1,
            start_finish_pitlane_interval_2=self.start_finish_pitlane_interval_2,
            lap_time=self.lap_time,
            speed_trap=self.speed_trap,
            refresh_rate_ms=self.refresh_rate_ms,
        )

    def update(
        self,
        packet_sequence: int,
        timestamp_sf1: int,
        timestamp_sf2: int,
        timestamp_pit1: int,
        timestamp_pit2: int,
    ) -> tuple[SlotState, bool, bool]:
        """Apply a new Slot notification packet.

        Returns:
            Tuple of ``(slot_state, start_finish_updated, pitlane_updated)``.
        """
        self._packet_sequence = packet_sequence

        sf_updated = False
        if self._sf1 != timestamp_sf1:
            if timestamp_sf1 > 0 and self._sf1 > 0:
                self._sf1_prev = self._sf1
            else:
                self._sf1_prev = None
            self._sf1 = timestamp_sf1
            if timestamp_sf1 > 0:
                sf_updated = True

        if self._sf2 != timestamp_sf2:
            if timestamp_sf2 > 0 and self._sf2 > 0:
                self._sf2_prev = self._sf2
            else:
                self._sf2_prev = None
            self._sf2 = timestamp_sf2
            if timestamp_sf2 > 0:
                sf_updated = True

        pit_updated = False
        if self._pit1 != timestamp_pit1:
            self._pit1 = timestamp_pit1
            if timestamp_pit1 > 0:
                pit_updated = True

        if self._pit2 != timestamp_pit2:
            self._pit2 = timestamp_pit2
            if timestamp_pit2 > 0:
                pit_updated = True

        self._refresh_prev = self._refresh_last
        self._refresh_last = self._clock()

        return self.snapshot(), sf_updated, pit_updated


class ThrottleTracker:
    """Tracks previous throttle timestamp and refresh interval across notifications."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._timestamp_prev: int | None = None
        self._refresh_last: float | None = None
        self._refresh_prev: float | None = None
        self._current: ThrottleState | None = None

    def reset(self) -> None:
        """Reset tracked state."""
        self._timestamp_prev = None
        self._refresh_last = None
        self._refresh_prev = None
        self._current = None

    @property
    def current(self) -> ThrottleState | None:
        return self._current

    def update(self, decoded: ThrottleState) -> ThrottleState:
        """Enrich a decoded ThrottleState with interval and refresh rate metrics."""
        timestamp_interval: int | None = None
        if self._timestamp_prev is not None:
            timestamp_interval = decoded.timestamp - self._timestamp_prev
        self._timestamp_prev = decoded.timestamp

        self._refresh_prev = self._refresh_last
        self._refresh_last = self._clock()

        refresh_rate_ms: int | None = None
        if self._refresh_last is not None and self._refresh_prev is not None:
            refresh_rate_ms = round((self._refresh_last - self._refresh_prev) * 1000)

        enriched = ThrottleState(
            packet_sequence=decoded.packet_sequence,
            pic_version=decoded.pic_version,
            base_version=decoded.base_version,
            is_digital=decoded.is_digital,
            cars=decoded.cars,
            timestamp=decoded.timestamp,
            timestamp_interval=timestamp_interval,
            refresh_rate_ms=refresh_rate_ms,
        )
        self._current = enriched
        return enriched
