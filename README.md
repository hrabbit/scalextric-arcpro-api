# scalextric-arcpro-api

Cross-platform async Python BLE library for **Scalextric ARC** (`ARC ONE`, `ARC AIR`, `ARC PRO`) powerbases, built on [`bleak`](https://github.com/hbldh/bleak) with full PEP 561 type annotations (`py.typed`).

---

## Installation & Integration

Requires **Python 3.10+**.

### Install from GitHub (recommended)
```bash
# Latest from the develop branch
pip install "git+https://github.com/hrabbit/scalextric-arcpro-api.git@develop"

# Pinned to a specific release tag (e.g. v0.1.0)
pip install "git+https://github.com/hrabbit/scalextric-arcpro-api.git@v0.1.0"
```

**In `requirements.txt`:**
```text
scalextric-arcpro-api @ git+https://github.com/hrabbit/scalextric-arcpro-api.git@develop
```

**In `pyproject.toml`:**
```toml
dependencies = [
    "scalextric-arcpro-api @ git+https://github.com/hrabbit/scalextric-arcpro-api.git@develop",
]
```

### Local / development install
```bash
# Editable local install (changes take effect immediately)
pip install -e /path/to/scalextric-arcpro-api

# With development tools (pytest, pytest-asyncio, pytest-cov, ruff)
pip install -e "/path/to/scalextric-arcpro-api[dev]"
```

### Vendoring directly into an existing project
Copy `src/scalextric_arcpro_api/` into your project and add `bleak>=0.22.0` to your dependencies. All internal imports are relative, so it works from any package path.

---

## Quick Start

```python
import asyncio
from scalextric_arcpro_api import (
    CarCommand,
    CommandState,
    CommandType,
    DisconnectEvent,
    ScalextricArcClient,
    ScalextricArcListener,
    SlotState,
    ThrottleProfile,
    ThrottleState,
)


class RaceListener(ScalextricArcListener):
    def on_throttle_changed(self, state: ThrottleState) -> None:
        car1 = state.car(1)
        if car1.is_connected:
            print(f"Car 1 throttle={car1.value} brake={car1.brake_button}")

    async def on_slot_changed(self, state: SlotState) -> None:
        if state.lap_time_seconds is not None:
            print(f"Car {state.car_id} lap: {state.lap_time_seconds:.2f}s")

    async def on_disconnected(self, event: DisconnectEvent) -> None:
        if event.unexpected:
            print(f"Unexpected disconnect from {event.address} — trigger reconnect")


async def main() -> None:
    async with ScalextricArcClient() as client:
        client.add_listener(RaceListener())

        # Start racing with 100% power on car 1
        cmd = CommandState(command=CommandType.POWER_ON_RACING).with_car(
            1, CarCommand(power_multiplier=63)
        )
        await client.send_command(cmd)

        # Upload default linear 64-point throttle curve for car 1
        await client.set_throttle_profile(1, ThrottleProfile.linear(1))

        # Program a digital car's ID
        await client.set_car_id(1)

        await asyncio.sleep(10)


asyncio.run(main())
```

---

## Public API Reference

All public symbols are exported from the top-level `scalextric_arcpro_api` package.

### `ScalextricArcClient`

```python
ScalextricArcClient(
    address: str | BLEDevice | None = None,
    *,
    connect_timeout: float = 10.0,
    client_factory: BleakClientFactory = BleakClient,
)
```

- Supports `async with client:` (calls `connect()` on enter, `disconnect()` on exit).
- `address` may be a BLE MAC address (Linux/Windows), CoreBluetooth UUID (macOS), a `bleak.backends.device.BLEDevice`, or `None` to auto-discover on `connect()`.

#### Discovery & Connection
| Method | Returns | Description |
|---|---|---|
| `await ScalextricArcClient.discover(timeout=10.0)` | `list[BLEDevice]` | Scan for nearby Scalextric ARC powerbases (matches service UUID `00003b08-...` or device name `"Scalextric ARC"`). |
| `await ScalextricArcClient.discover_with_info(timeout=10.0)` | `list[tuple[BLEDevice, AdvertisementData]]` | Same as `discover()`, also returning BLE `AdvertisementData` (RSSI, TX power, service UUIDs, etc.). |
| `await client.connect(address=None, *, discovery_timeout=10.0)` | `None` | Connect, populate `ConnectionState` (`rssi`, `device_properties`, `model_number`), enumerate GATT characteristics, read initial values, and subscribe to `Slot`, `Throttle`, and `Track` notifications. |
| `await client.disconnect()` | `None` | Stop notifications, disconnect cleanly, and emit `DisconnectEvent(unexpected=False)` if connected. |

#### Protocol Actions (Read / Write)
| Method | Returns | Description |
|---|---|---|
| `await client.set_car_id(car_id, *, response=True)` | `CarIdState` | Write 1-byte Car ID (`0..255`, typically `1..6`) to program a digital car. |
| `await client.read_car_id()` | `CarIdState` | Read current Car ID characteristic value. |
| `await client.send_command(command, *, response=True)` | `CommandState` | Write 20-byte `CommandState` (race state + per-car power, ghost, rumble, brake, KERS). |
| `await client.read_command()` | `CommandState` | Read current Command characteristic value. |
| `await client.set_throttle_profile(car_id, values, *, response=True)` | `ThrottleProfile` | Write a 64-point throttle curve (`Sequence[int]` or `ThrottleProfile`) for `car_id` `1..6` as four 20-byte packets. |
| `await client.read_track()` | `TrackState` | Read current 7-byte Track characteristic value. |
| `await client.reset_practice_session()` | `tuple[PracticeSessionCarState, ...]` | Reset all 6 cars in the practice session tracker and emit `PRACTICE_SESSION_CHANGED` for each. |

All writes are serialized internally with an `asyncio.Lock`.

#### Cached State Properties
| Property | Type | Description |
|---|---|---|
| `client.is_connected` | `bool` | Whether the underlying BLE link is active. |
| `client.connection_state` | `ConnectionState` | Current `ConnectionStateType`, `address`, `name`, `model_number`, `rssi`, and `device_properties`. |
| `client.gatt_characteristics` | `tuple[GattCharacteristicInfo, ...]` | All discovered GATT characteristics sorted by UUID. |
| `client.car_id_state` | `CarIdState` | Last read/written Car ID. |
| `client.command_state` | `CommandState` | Last read/written Command state. |
| `client.slot_states` | `tuple[SlotState, ...]` | Current slot timing snapshots for cars `1..6`. |
| `client.throttle_state` | `ThrottleState \| None` | Latest Throttle notification (or `None` before first packet). |
| `client.throttle_profiles` | `tuple[ThrottleProfile, ...]` | Current 64-point profiles for cars `1..6` (initialized to linear curves). |
| `client.track_state` | `TrackState \| None` | Latest Track state. |
| `client.practice_session` | `tuple[PracticeSessionCarState, ...]` | Practice session stats for cars `1..6`. |

---

## Events & Listening

Every event hook supports **both synchronous (`def`) and asynchronous (`async def`) callbacks**. Exceptions raised inside user callbacks are caught and logged so one failing listener cannot disrupt BLE notifications.

### Listener Class (`ScalextricArcListener`)
Subclass `ScalextricArcListener` and override only the hooks you need, then register with `unsub = client.add_listener(listener)` (and unregister via `unsub()` or `client.remove_listener(listener)`):

| Method | Event Payload | `EventType` | Convenience Method |
|---|---|---|---|
| `on_connection_changed(state)` | `ConnectionState` | `EventType.CONNECTION_CHANGED` | `client.on_connection_changed(cb)` |
| `on_disconnected(event)` | `DisconnectEvent` | `EventType.DISCONNECTED` | `client.on_disconnected(cb)` |
| `on_car_id_changed(state)` | `CarIdState` | `EventType.CAR_ID_CHANGED` | `client.on_car_id_changed(cb)` |
| `on_command_changed(state)` | `CommandState` | `EventType.COMMAND_CHANGED` | `client.on_command_changed(cb)` |
| `on_slot_changed(state)` | `SlotState` | `EventType.SLOT_CHANGED` | `client.on_slot_changed(cb)` |
| `on_throttle_changed(state)` | `ThrottleState` | `EventType.THROTTLE_CHANGED` | `client.on_throttle_changed(cb)` |
| `on_throttle_profile_changed(profile)` | `ThrottleProfile` | `EventType.THROTTLE_PROFILE_CHANGED` | `client.on_throttle_profile_changed(cb)` |
| `on_track_changed(state)` | `TrackState` | `EventType.TRACK_CHANGED` | `client.on_track_changed(cb)` |
| `on_practice_session_changed(state)` | `PracticeSessionCarState` | `EventType.PRACTICE_SESSION_CHANGED` | `client.on_practice_session_changed(cb)` |

Every `client.on_*` and `client.subscribe(EventType, cb)` call returns an `Unsubscribe` callable (`() -> None`).

### Handling Disconnects (Client-Driven Reconnection)
`scalextric_arcpro_api` does **not** run a hidden auto-reconnect loop; reconnection policy is owned by the host application via `on_disconnected`:

```python
async def handle_disconnect(event: DisconnectEvent) -> None:
    if event.unexpected:
        # Decide whether/when to reconnect in your app
        await asyncio.sleep(3.0)
        await client.connect()

client.on_disconnected(handle_disconnect)
```

`ConnectionStateType` transitions:
- Normal connect: `DISABLED` → `ENABLED` → (`DISCOVERING` if auto-discovering) → `CONNECTED` → `INITIALIZED`
- Intentional `disconnect()`: → `DISABLED` + `DisconnectEvent(unexpected=False)`
- Unexpected BLE drop: → `ENABLED` + `DisconnectEvent(unexpected=True)`

---

## Models, Ranges & Protocol Notes

- **Car IDs**: 1-based (`1..6`) across `CommandState.car(car_id)`, `CommandState.with_car(car_id, ...)`, `ThrottleState.car(car_id)`, `ThrottleProfile`, `SlotState`, and `PracticeSessionCarState`.
- **`CommandType` (`IntEnum`)**:
  - `0` — `NO_POWER_TIMER_STOPPED` *(automatically resets `PracticeSessionTracker`)*
  - `1` — `NO_POWER_TIMER_TICKING`
  - `2` — `POWER_ON_RACE_TRIGGER`
  - `3` — `POWER_ON_RACING`
  - `4` — `POWER_ON_TIMER_HALT`
  - `5` — `NO_POWER_REBOOT_PIC18`
- **`CarCommand` bounds**:
  - `power_multiplier`: `0..63` (6-bit)
  - `power_bit_six`: `bool`
  - `ghost`: `bool` (when `True`, powerbase drives the car at `power_multiplier` without a handset; BLE does not support automated lane changing)
  - `rumble`: `0..255`
  - `brake`: `0..255`
  - `kers`: `bool`
- **Timestamps & lap times**: Powerbase timestamps are `uint32` counters in **10ms ticks (centiseconds)**. `SlotState.lap_time_seconds`, `PracticeSessionLap.lap_time_seconds`, and `PracticeSessionCarState.fastest_lap_time_seconds` convert ticks to `float` seconds (`ticks / 100.0`).
- **Controller detection**: `CarThrottle.is_connected` is `True` when `controller_version < 255`. In analog mode (`is_digital=False`), only cars 1 and 2 can be active controllers.
- **Throttle profiles**: Exactly 64 integer values (`0..255`). `ThrottleProfile.linear(car_id)` generates the default curve (`[3, 7, 11, ..., 255]`).

---

## Exceptions

All library exceptions inherit from `ScxBleError`:

| Exception | When Raised |
|---|---|
| `DeviceNotFoundError` | `connect()` with `address=None` finds no advertising Scalextric ARC powerbase. |
| `NotConnectedError` | A read/write method is called while disconnected. |
| `CharacteristicNotFoundError` | A required GATT characteristic UUID is missing from the connected device. |
| `ProtocolError` | A parameter is out of valid range or a received BLE payload is malformed. |

---

## Integrating with a Synchronous Host App

If your host application is synchronous (e.g., Tkinter, PyQt, Flask, or a standard script), run `scalextric_arcpro_api` on a dedicated `asyncio` event loop in a background thread:

```python
import asyncio
import threading
from scalextric_arcpro_api import CommandState, CommandType, ScalextricArcClient

loop = asyncio.new_event_loop()
threading.Thread(target=loop.run_forever, daemon=True).start()

client = ScalextricArcClient()
asyncio.run_coroutine_threadsafe(client.connect(), loop).result()
asyncio.run_coroutine_threadsafe(
    client.send_command(CommandState(command=CommandType.POWER_ON_RACING)), loop
).result()
```

---

## Testing Your Integration Without Hardware

`ScalextricArcClient` accepts a `client_factory` parameter (defaulting to `bleak.BleakClient`), allowing your host project to inject a mock BLE client in unit tests without hardware. See [tests/test_client.py](tests/test_client.py) for a complete `FakeBleakClient` example.

Stateless binary codecs (`encode_command`, `decode_command`, `decode_slot_packet`, `decode_throttle`, `encode_throttle_profile`, `decode_track`, `encode_car_id`, `decode_car_id`) and trackers (`SlotTracker`, `ThrottleTracker`, `PracticeSessionTracker`) can also be imported and tested directly.

---

## Examples & Development

Run the included CLI examples against a physical powerbase:
```bash
# Discover advertising powerbases (use --probe or --pro-only to check Model Number)
python examples/discover_devices.py --pro-only

# Interactive session to inspect GATT, view events, and send commands
python examples/sample_client.py
```

Run linting and the test suite (enforces 100% statement & branch coverage):
```bash
ruff check src tests examples
ruff format --check src tests examples
pytest
```

### Cross-Platform Notes
- **Linux**: Requires BlueZ (5.55+) and D-Bus/Bluetooth permissions.
- **macOS**: Requires Bluetooth permission for the terminal/host app; `device.address` is a CoreBluetooth UUID rather than a MAC address (prefer `discover()` over hardcoding MACs).
- **Windows**: Uses `bleak`'s built-in WinRT backend on Windows 10/11.

---

## Acknowledgements & References

This library is heavily based on the protocol mapping, state tracking, and GATT characteristic implementations in the [ScalextricArcBleProtocolExplorer](https://github.com/RazManager/ScalextricArcBleProtocolExplorer) project by **RazManager**. Huge thanks to the authors and contributors of that repository for their thorough work documenting and exploring the Scalextric ARC BLE protocol and making it accessible to the community.
