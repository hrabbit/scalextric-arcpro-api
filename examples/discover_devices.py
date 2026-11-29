#!/usr/bin/env python3
"""Scan for ready Scalextric ARC / ARC PRO BLE powerbases."""

from __future__ import annotations

import argparse
import asyncio
import logging

from bleak.backends.device import BLEDevice

from scalextric_arcpro_api import (
    FIRMWARE_REVISION_UUID,
    MANUFACTURER_NAME_UUID,
    MODEL_NUMBER_UUID,
    ScalextricArcClient,
    ScxBleError,
)


async def _probe_device(device: BLEDevice, timeout: float) -> dict[str, str | None]:
    """Briefly connect to read Model Number, Manufacturer, and Firmware Revision."""
    client = ScalextricArcClient(address=device, connect_timeout=timeout)
    try:
        await client.connect()
        chars = {c.uuid: c.value for c in client.gatt_characteristics}
        return {
            "model": client.connection_state.model_number or chars.get(MODEL_NUMBER_UUID),
            "manufacturer": chars.get(MANUFACTURER_NAME_UUID),
            "firmware": chars.get(FIRMWARE_REVISION_UUID),
        }
    finally:
        await client.disconnect()


async def scan_once(args: argparse.Namespace) -> int:
    print(f"Scanning for Scalextric ARC powerbases ({args.timeout:.1f}s)...")
    devices = await ScalextricArcClient.discover(timeout=args.timeout)

    if not devices:
        print("No ready Scalextric ARC powerbases found.")
        return 1

    found_count = 0
    for idx, device in enumerate(devices, start=1):
        name = (device.name or "Scalextric ARC").strip()
        if args.probe or args.pro_only:
            try:
                info = await _probe_device(device, timeout=args.timeout)
            except (ScxBleError, OSError, asyncio.TimeoutError) as exc:
                print(f"  [{idx}] {device.address}  name={name!r}  (probe failed: {exc})")
                continue

            model = info["model"] or "Unknown"
            if args.pro_only and "PRO" not in model.upper():
                continue

            found_count += 1
            print(
                f"  [{found_count}] {device.address}  name={name!r}  "
                f"model={model!r}  fw={info['firmware'] or '-'!r}  "
                f"mfr={info['manufacturer'] or '-'!r}"
            )
        else:
            found_count += 1
            print(f"  [{found_count}] {device.address}  name={name!r}")

    if found_count == 0:
        print("No matching ARC PRO powerbases found.")
        return 1

    print(f"Found {found_count} ready device(s).")
    return 0


async def run(args: argparse.Namespace) -> int:
    if not args.watch:
        return await scan_once(args)

    try:
        while True:
            await scan_once(args)
            print(f"Waiting {args.interval:.1f}s before next scan (Ctrl+C to stop)...\n")
            await asyncio.sleep(args.interval)
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("\nStopped.")
        return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Discover ready Scalextric ARC / ARC PRO BLE powerbases."
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        help="BLE scan and probe timeout in seconds (default: 10.0).",
    )
    parser.add_argument(
        "--probe",
        action="store_true",
        help="Briefly connect to each device to read its model number and firmware version.",
    )
    parser.add_argument(
        "--pro-only",
        action="store_true",
        help="Probe discovered devices and list only ARC PRO powerbases.",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="Continuously scan until interrupted.",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=5.0,
        help="Delay in seconds between scans when --watch is set (default: 5.0).",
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
