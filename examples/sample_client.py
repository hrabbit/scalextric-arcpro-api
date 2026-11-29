#!/usr/bin/env python3
"""Interactive sample client for scalextric_arcpro_api against a Scalextric ARC powerbase."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from dataclasses import replace

from scalextric_arcpro_api import (
    CarIdState,
    CommandState,
    CommandType,
    ConnectionState,
    DisconnectEvent,
    PracticeSessionCarState,
    ScalextricArcClient,
    ScalextricArcListener,
    ScxBleError,
    SlotState,
    ThrottleProfile,
    ThrottleState,
    TrackState,
)


class ConsoleListener(ScalextricArcListener):
    """Prints incoming Scalextric ARC events to the console."""

    def __init__(self, *, show_throttle: bool = False) -> None:
        self.show_throttle = show_throttle

    def on_connection_changed(self, state: ConnectionState) -> None:
        print(
            f"[EVENT connection] state={state.state.value} "
            f"address={state.address} model={state.model_number}"
        )

    def on_disconnected(self, event: DisconnectEvent) -> None:
        reason = "unexpected" if event.unexpected else "intentional"
        print(f"[EVENT disconnected] address={event.address} reason={reason}")

    def on_car_id_changed(self, state: CarIdState) -> None:
        print(f"[EVENT car_id] car_id={state.car_id}")

    def on_command_changed(self, state: CommandState) -> None:
        print(f"[EVENT command] command={state.command.name} ({int(state.command)})")

    def on_slot_changed(self, state: SlotState) -> None:
        lap_str = f"{state.lap_time_seconds:.2f}s" if state.lap_time_seconds is not None else "-"
        print(
            f"[EVENT slot] car={state.car_id} seq={state.packet_sequence} "
            f"lap={lap_str} speed_trap={state.speed_trap} "
            f"sf1={state.timestamp_start_finish_1} sf2={state.timestamp_start_finish_2}"
        )

    def on_throttle_changed(self, state: ThrottleState) -> None:
        if not self.show_throttle:
            return
        active = ", ".join(
            f"c{c.car_id}:{c.value}"
            f"{'B' if c.brake_button else ''}"
            f"{'L' if c.lane_change_button else ''}"
            for c in state.cars
            if c.is_connected
        )
        print(
            f"[EVENT throttle] seq={state.packet_sequence} digital={state.is_digital} "
            f"ts={state.timestamp} [{active or 'no controllers'}]"
        )

    def on_throttle_profile_changed(self, profile: ThrottleProfile) -> None:
        print(
            f"[EVENT throttle_profile] car={profile.car_id} "
            f"first={profile.values[0]} last={profile.values[-1]}"
        )

    def on_track_changed(self, state: TrackState) -> None:
        print(
            f"[EVENT track] seq={state.packet_sequence} "
            f"track1={state.track_1} track2={state.track_2} ts={state.timestamp}"
        )

    def on_practice_session_changed(self, state: PracticeSessionCarState) -> None:
        fastest = (
            f"{state.fastest_lap_time_seconds:.2f}s"
            if state.fastest_lap_time_seconds is not None
            else "-"
        )
        print(
            f"[EVENT practice] car={state.car_id} active={state.controller_or_ghost_on} "
            f"laps={state.laps} fastest={fastest} speed_trap={state.fastest_speed_trap} "
            f"pitstop={state.analog_pitstop}"
        )


HELP_TEXT = """
Commands:
  help                              Show this help message
  info                              Show connection info and GATT characteristics
  state                             Show current cached states
  cmd <0-5>                         Set CommandType:
                                      0=NO_POWER_TIMER_STOPPED  1=NO_POWER_TIMER_TICKING
                                      2=POWER_ON_RACE_TRIGGER   3=POWER_ON_RACING
                                      4=POWER_ON_TIMER_HALT     5=NO_POWER_REBOOT_PIC18
  power <car 1-6> <0-63>            Set car power multiplier and write command
  ghost <car 1-6> <on|off>          Set car ghost mode and write command
  rumble <car 1-6> <0-255>          Set car rumble intensity and write command
  brake <car 1-6> <0-255>           Set car brake value and write command
  kers <car 1-6> <on|off>           Set car KERS flag and write command
  carid <0-255>                     Write Car ID characteristic
  profile <car 1-6> [linear|half]   Write 64-point throttle profile
  reset                             Reset practice session
  throttle <on|off>                 Toggle live throttle event printing
  quit                              Disconnect and exit
""".strip()


def _parse_bool(raw: str) -> bool:
    val = raw.lower()
    if val in ("on", "true", "1", "yes"):
        return True
    if val in ("off", "false", "0", "no"):
        return False
    raise ValueError(f"Expected on/off, got {raw!r}")


async def _handle_line(line: str, client: ScalextricArcClient, listener: ConsoleListener) -> bool:
    parts = line.strip().split()
    if not parts:
        return True

    cmd = parts[0].lower()

    if cmd in ("quit", "exit", "q"):
        return False

    if cmd == "help":
        print(HELP_TEXT)
        return True

    if cmd == "info":
        cs = client.connection_state
        print(
            f"Connection: {cs.state.value} | Address: {cs.address} | "
            f"Model: {cs.model_number} | RSSI: {cs.rssi}"
        )
        if cs.device_properties:
            print(f"Device Properties: {cs.device_properties}")
        print(f"GATT Characteristics ({len(client.gatt_characteristics)}):")
        for ch in client.gatt_characteristics:
            props = ",".join(ch.properties)
            val = f" value={ch.value!r}" if ch.value is not None else ""
            print(f"  {ch.uuid}  {ch.name or 'Unknown':<20} [{props}]{val}")
        return True

    if cmd == "state":
        print(f"Car ID:  {client.car_id_state}")
        print(f"Command: {client.command_state.command.name}")
        for idx, c in enumerate(client.command_state.cars, start=1):
            print(
                f"  Car {idx}: power={c.power_multiplier} ghost={c.ghost} "
                f"rumble={c.rumble} brake={c.brake} kers={c.kers}"
            )
        print(f"Track:   {client.track_state}")
        print("Practice session:")
        for ps in client.practice_session:
            print(
                f"  Car {ps.car_id}: active={ps.controller_or_ghost_on} laps={ps.laps} "
                f"fastest={ps.fastest_lap_time_seconds} pitstop={ps.analog_pitstop}"
            )
        return True

    if cmd == "throttle" and len(parts) == 2:
        listener.show_throttle = _parse_bool(parts[1])
        print(f"Throttle event logging: {'ON' if listener.show_throttle else 'OFF'}")
        return True

    if cmd == "cmd" and len(parts) == 2:
        command_type = CommandType(int(parts[1]))
        updated = replace(client.command_state, command=command_type)
        await client.send_command(updated)
        return True

    if cmd == "power" and len(parts) == 3:
        car_id, power = int(parts[1]), int(parts[2])
        car_cmd = replace(client.command_state.car(car_id), power_multiplier=power)
        await client.send_command(client.command_state.with_car(car_id, car_cmd))
        return True

    if cmd == "ghost" and len(parts) == 3:
        car_id, enabled = int(parts[1]), _parse_bool(parts[2])
        car_cmd = replace(client.command_state.car(car_id), ghost=enabled)
        await client.send_command(client.command_state.with_car(car_id, car_cmd))
        return True

    if cmd == "rumble" and len(parts) == 3:
        car_id, rumble = int(parts[1]), int(parts[2])
        car_cmd = replace(client.command_state.car(car_id), rumble=rumble)
        await client.send_command(client.command_state.with_car(car_id, car_cmd))
        return True

    if cmd == "brake" and len(parts) == 3:
        car_id, brake = int(parts[1]), int(parts[2])
        car_cmd = replace(client.command_state.car(car_id), brake=brake)
        await client.send_command(client.command_state.with_car(car_id, car_cmd))
        return True

    if cmd == "kers" and len(parts) == 3:
        car_id, enabled = int(parts[1]), _parse_bool(parts[2])
        car_cmd = replace(client.command_state.car(car_id), kers=enabled)
        await client.send_command(client.command_state.with_car(car_id, car_cmd))
        return True

    if cmd == "carid" and len(parts) == 2:
        await client.set_car_id(int(parts[1]))
        return True

    if cmd == "profile" and len(parts) in (2, 3):
        car_id = int(parts[1])
        preset = parts[2].lower() if len(parts) == 3 else "linear"
        if preset == "linear":
            profile = ThrottleProfile.linear(car_id)
        elif preset == "half":
            base = ThrottleProfile.linear(car_id)
            profile = ThrottleProfile.from_sequence(car_id, [v // 2 for v in base.values])
        else:
            raise ValueError(f"Unknown profile preset {preset!r}; use 'linear' or 'half'")
        await client.set_throttle_profile(car_id, profile)
        return True

    if cmd == "reset":
        await client.reset_practice_session()
        return True

    print(f"Unknown or malformed command: {line!r}. Type 'help' for usage.")
    return True


async def run(args: argparse.Namespace) -> int:
    listener = ConsoleListener(show_throttle=args.show_throttle)
    client = ScalextricArcClient(address=args.address, connect_timeout=args.timeout)
    client.add_listener(listener)

    print("Connecting to Scalextric ARC powerbase...")
    try:
        await client.connect(discovery_timeout=args.timeout)
    except ScxBleError as exc:
        print(f"Connection failed: {exc}", file=sys.stderr)
        return 1

    print("Connected! Type 'help' for available commands, 'quit' to exit.")
    try:
        while True:
            try:
                line = await asyncio.to_thread(input, "scx> ")
            except (EOFError, KeyboardInterrupt):
                print()
                break

            try:
                keep_going = await _handle_line(line, client, listener)
            except (ValueError, ScxBleError) as exc:
                print(f"Error: {exc}")
                keep_going = True

            if not keep_going:
                break
    finally:
        await client.disconnect()
        print("Disconnected.")

    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Interactive sample client for scalextric_arcpro_api (Scalextric ARC BLE)."
    )
    parser.add_argument(
        "--address",
        default=None,
        help="Optional BLE address/UUID of the powerbase (auto-discovers if omitted).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        help="BLE discovery and connection timeout in seconds (default: 10.0).",
    )
    parser.add_argument(
        "--show-throttle",
        action="store_true",
        help="Print every incoming throttle notification on startup.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug logging.",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
