"""Pytest unit tests for SlotTracker, ThrottleTracker, and PracticeSessionTracker."""

from __future__ import annotations

import pytest

from scalextric_arcpro_api import (
    PracticeSessionTracker,
    SlotTracker,
    ThrottleTracker,
    decode_throttle,
)


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestSlotTracker:
    def test_lap_time_single_and_multi_lane(self) -> None:
        clock = FakeClock()
        tracker = SlotTracker(car_id=1, clock=clock)

        # Initial empty snapshot
        empty = tracker.snapshot()
        assert empty.lap_time is None
        assert empty.speed_trap is None
        assert empty.start_finish_pitlane_interval_1 is None
        assert empty.start_finish_pitlane_interval_2 is None
        assert empty.refresh_rate_ms is None

        # First crossing on lane 1 -> no lap time yet
        state, sf_upd, pit_upd = tracker.update(1, 1000, 0, 0, 0)
        assert sf_upd is True
        assert pit_upd is False
        assert state.lap_time is None
        assert state.refresh_rate_ms is None

        # Pitlane crossing on lane 1 -> speed trap = 1040 - 1000 = 40
        clock.advance(0.15)
        state, sf_upd, pit_upd = tracker.update(2, 1000, 0, 1040, 0)
        assert sf_upd is False
        assert pit_upd is True
        assert state.speed_trap == 40
        assert state.start_finish_pitlane_interval_1 == 40
        assert state.refresh_rate_ms == 150

        # Second crossing on lane 2 -> lap time = 1520 - 1000 = 520 (5.20s)
        clock.advance(0.25)
        state, sf_upd, pit_upd = tracker.update(3, 1000, 1520, 1040, 0)
        assert sf_upd is True
        assert pit_upd is False
        assert state.lap_time == 520
        assert state.lap_time_seconds == pytest.approx(5.20)

        # Pitlane crossing on lane 2 (pit2 > pit1) -> speed trap = 1560 - 1520 = 40
        state, sf_upd, pit_upd = tracker.update(4, 1000, 1520, 1040, 1560)
        assert sf_upd is False
        assert pit_upd is True
        assert state.speed_trap == 40
        assert state.start_finish_pitlane_interval_2 == 40

        # Third crossing on lane 2 -> both sf2_prev (1520) and sf1 (1000) exist -> max is 1520
        state, sf_upd, _ = tracker.update(5, 1000, 2000, 1040, 1560)
        assert sf_upd is True
        assert state.lap_time == 480

        # Next crossing on lane 1 -> both sf1_prev (1000) and sf2 (2000) exist -> max is 2000
        state, sf_upd, _ = tracker.update(6, 2500, 2000, 1040, 1560)
        assert sf_upd is True
        assert state.lap_time == 500

        # Pitlane crossing on lane 1 with pit1 > pit2
        state, _, pit_upd = tracker.update(7, 2500, 2000, 2530, 1560)
        assert pit_upd is True
        assert state.speed_trap == 30

        # Reset clears everything
        tracker.reset()
        reset_snap = tracker.snapshot()
        assert reset_snap.packet_sequence is None
        assert reset_snap.timestamp_start_finish_1 == 0
        assert reset_snap.lap_time is None

    def test_lane1_only_and_lane2_only_and_zero_resets(self) -> None:
        tracker = SlotTracker(car_id=2)

        # Lane 1 consecutive crossings without lane 2 -> uses sf1_prev
        tracker.update(1, 100, 0, 0, 0)
        state, sf_upd, _ = tracker.update(2, 600, 0, 0, 0)
        assert sf_upd is True
        assert state.lap_time == 500

        # Reset sf1 to 0 -> sf_upd is False and sf1_prev cleared
        state, sf_upd, pit_upd = tracker.update(3, 0, 0, 0, 0)
        assert sf_upd is False
        assert pit_upd is False
        assert state.lap_time is None

        # Lane 2 only first crossing -> no lap time yet
        state, sf_upd, _ = tracker.update(4, 0, 200, 0, 0)
        assert sf_upd is True
        assert state.lap_time is None

        # Lane 2 only second crossing -> uses sf2_prev
        state, sf_upd, _ = tracker.update(5, 0, 750, 0, 0)
        assert sf_upd is True
        assert state.lap_time == 550

        # Lane 2 pitlane only
        state, _, pit_upd = tracker.update(6, 0, 750, 0, 790)
        assert pit_upd is True
        assert state.speed_trap == 40

        # Reset lane 2 sf & pit to 0
        state, sf_upd, pit_upd = tracker.update(7, 0, 0, 0, 0)
        assert sf_upd is False
        assert pit_upd is False
        assert state.speed_trap is None

        # Lane 1 crossing after lane 2 exists (no sf1_prev yet) -> uses sf2
        tracker.update(8, 0, 300, 0, 0)
        state, sf_upd, _ = tracker.update(9, 800, 300, 0, 0)
        assert sf_upd is True
        assert state.lap_time == 500

        # Pitlane timestamp without corresponding start/finish -> speed_trap is None
        tracker.reset()
        state, _, pit_upd = tracker.update(10, 0, 0, 500, 0)
        assert pit_upd is True
        assert state.speed_trap is None

        # Reset pit1 back to 0 -> pit_upd is False
        state, _, pit_upd = tracker.update(11, 0, 0, 0, 0)
        assert pit_upd is False
        assert state.speed_trap is None

        tracker.reset()
        state, _, pit_upd = tracker.update(12, 0, 0, 0, 500)
        assert pit_upd is True
        assert state.speed_trap is None


class TestThrottleTracker:
    def test_intervals_and_reset(self) -> None:
        clock = FakeClock()
        tracker = ThrottleTracker(clock=clock)
        assert tracker.current is None

        pkt1 = bytearray(20)
        pkt1[7:11] = (1000).to_bytes(4, "little")
        s1 = tracker.update(decode_throttle(pkt1))
        assert s1.timestamp_interval is None
        assert s1.refresh_rate_ms is None
        assert tracker.current == s1

        clock.advance(0.05)
        pkt2 = bytearray(20)
        pkt2[7:11] = (1005).to_bytes(4, "little")
        s2 = tracker.update(decode_throttle(pkt2))
        assert s2.timestamp_interval == 5
        assert s2.refresh_rate_ms == 50

        tracker.reset()
        assert tracker.current is None


class TestPracticeSessionTracker:
    def test_laps_fastest_speed_trap_and_ring_buffer(self) -> None:
        ps = PracticeSessionTracker()

        # Invalid car IDs return None / raise ValueError
        assert ps.record_lap_time(0, 500) is None
        assert ps.record_speed_trap(0, 40) is None
        assert ps.record_speed_trap(1, 40) is None  # no laps yet
        with pytest.raises(ValueError, match="car_id"):
            ps.snapshot(7)

        # First crossing (lap_time=None) starts lap 0
        s = ps.record_lap_time(1, None)
        assert s is not None
        assert s.laps == 0
        assert s.analog_pitstop is True
        assert s.fastest_lap_time is None

        # Record 6 timed laps to test 5-lap ring buffer and fastest tracking
        for lt in (600, 550, 580, 520, 590, 530):
            s = ps.record_lap_time(1, lt)
        assert s is not None
        assert s.laps == 6
        assert s.fastest_lap_time == 520
        assert s.fastest_lap_time_seconds == pytest.approx(5.20)
        assert [lap.lap for lap in s.latest_laps] == [6, 5, 4, 3, 2]

        # Speed trap clears analog_pitstop and attaches to latest lap
        s = ps.record_speed_trap(1, 45)
        assert s is not None
        assert s.analog_pitstop is False
        assert s.fastest_speed_trap == 45
        assert s.latest_laps[0].speed_trap == 45

        # Slower speed trap does not replace fastest; faster one does; None leaves fastest intact
        s = ps.record_speed_trap(1, 60)
        assert s is not None and s.fastest_speed_trap == 45
        s = ps.record_speed_trap(1, 35)
        assert s is not None and s.fastest_speed_trap == 35
        s = ps.record_speed_trap(1, None)
        assert s is not None and s.fastest_speed_trap == 35

    def test_controller_and_ghost_flags(self) -> None:
        ps = PracticeSessionTracker()

        # Analog mode: only cars 1 and 2 can be controller_on
        changed = ps.update_controller_versions([1, 2, 3, 255, 255, 255], is_digital=False)
        assert [c.car_id for c in changed] == [1, 2]

        # Digital mode: car 3 now becomes active
        changed = ps.update_controller_versions([1, 2, 3, 255, 255, 255], is_digital=True)
        assert [c.car_id for c in changed] == [3]

        # Ghost on car 5 activates car 5
        changed = ps.update_ghost_flags([False, False, False, False, True, False])
        assert [c.car_id for c in changed] == [5]
        assert ps.snapshot(5).controller_or_ghost_on is True
