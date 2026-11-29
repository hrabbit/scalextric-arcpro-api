"""Pytest unit tests for EventChannel, EventDispatcher, and ScalextricArcListener."""

from __future__ import annotations

import logging

import pytest

from scalextric_arcpro_api import (
    CarIdState,
    EventChannel,
    EventDispatcher,
    EventType,
    ScalextricArcListener,
)


class TestEventChannel:
    async def test_subscribe_deduplicates_and_unsubscribe(self) -> None:
        channel: EventChannel[int] = EventChannel("numbers")
        seen: list[int] = []

        unsub1 = channel.subscribe(seen.append)
        # Re-subscribing same callback does not duplicate calls
        channel.subscribe(seen.append)

        await channel.emit(1)
        assert seen == [1]

        unsub1()
        # Unsubscribing again is a safe no-op
        channel.unsubscribe(seen.append)
        await channel.emit(2)
        assert seen == [1]

    async def test_clear_and_async_callback_and_error_isolation(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        channel: EventChannel[str] = EventChannel("demo")
        seen: list[str] = []

        def broken(_payload: str) -> None:
            raise RuntimeError("boom")

        async def async_cb(payload: str) -> None:
            seen.append(payload)

        channel.subscribe(broken)
        channel.subscribe(async_cb)

        with caplog.at_level(logging.ERROR):
            await channel.emit("hello")

        assert seen == ["hello"]
        assert "Unhandled exception" in caplog.text

        channel.clear()
        await channel.emit("ignored")
        assert seen == ["hello"]


class TestEventDispatcher:
    async def test_subscribe_unsubscribe_and_clear(self) -> None:
        dispatcher = EventDispatcher()
        received: list[CarIdState] = []

        dispatcher.subscribe(EventType.CAR_ID_CHANGED, received.append)
        await dispatcher.emit(EventType.CAR_ID_CHANGED, CarIdState(car_id=1))
        assert [r.car_id for r in received] == [1]

        dispatcher.unsubscribe(EventType.CAR_ID_CHANGED, received.append)
        await dispatcher.emit(EventType.CAR_ID_CHANGED, CarIdState(car_id=2))
        assert [r.car_id for r in received] == [1]

        dispatcher.subscribe(EventType.CAR_ID_CHANGED, received.append)
        dispatcher.clear()
        await dispatcher.emit(EventType.CAR_ID_CHANGED, CarIdState(car_id=3))
        assert [r.car_id for r in received] == [1]

    async def test_add_remove_listener_idempotent_and_duck_typed(self) -> None:
        dispatcher = EventDispatcher()
        received: list[int] = []

        class PartialListener(ScalextricArcListener):
            def on_car_id_changed(self, state: CarIdState) -> None:
                received.append(state.car_id)

        listener = PartialListener()
        unsub1 = dispatcher.add_listener(listener)
        # Adding the same listener a second time returns an unsubscribe handle without duplicating
        unsub2 = dispatcher.add_listener(listener)

        await dispatcher.emit(EventType.CAR_ID_CHANGED, CarIdState(car_id=4))
        assert received == [4]

        unsub2()
        # Removing an already-removed listener is a safe no-op
        unsub1()
        dispatcher.remove_listener(listener)

        await dispatcher.emit(EventType.CAR_ID_CHANGED, CarIdState(car_id=5))
        assert received == [4]

        # Duck-typed object that only defines one hook (other attributes missing -> None)
        class MinimalDuck:
            def on_car_id_changed(self, state: CarIdState) -> None:
                received.append(state.car_id)

        duck = MinimalDuck()
        unsub_duck = dispatcher.add_listener(duck)  # type: ignore[arg-type]
        await dispatcher.emit(EventType.CAR_ID_CHANGED, CarIdState(car_id=6))
        assert received == [4, 6]
        unsub_duck()
