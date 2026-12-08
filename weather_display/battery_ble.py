"""Read telemetry from a configured PACEEX battery over Bluetooth LE."""

import asyncio
import logging
import math
import os
import sys
from datetime import datetime, timezone
from threading import Event, Lock, Thread


async def poll_battery(name, address, stop, publish):
    from aiobmsble.bms.pace_bms import BMS
    from bleak import BleakScanner
    from bleak.exc import BleakBluetoothNotAvailableError, BleakError

    while not stop.is_set():
        try:
            if address:
                device = await BleakScanner.find_device_by_address(address, timeout=5)
            else:
                device = await BleakScanner.find_device_by_name(name, timeout=5)
            if stop.is_set():
                break
            if device is None:
                publish({"reason": "not_found"})
            else:
                bms = BMS(ble_device=device)
                try:
                    loop = asyncio.get_running_loop()
                    while not stop.is_set():
                        started = loop.time()
                        sample = await asyncio.wait_for(bms.async_update(), timeout=15)
                        publish(format_sample(sample))
                        await asyncio.to_thread(stop.wait, max(0, 1 - (loop.time() - started)))
                finally:
                    try:
                        await asyncio.wait_for(bms.disconnect(), timeout=8)
                    except (BleakError, OSError) as error:
                        if stop.is_set():
                            logging.warning("Could not disconnect the battery cleanly: %s", error)
                        raise
        except BleakBluetoothNotAvailableError:
            publish({"reason": "bluetooth_unavailable"})
        except (BleakError, OSError, ValueError):
            publish({"reason": "source_unavailable"})
        await asyncio.to_thread(stop.wait, 5)


def format_sample(sample):
    values = {}
    for field in ("battery_level", "voltage", "current", "power"):
        value = sample.get(field)
        if type(value) in (int, float) and math.isfinite(value):
            values[field] = value
    if "battery_level" in values and not 0 <= values["battery_level"] <= 100:
        values.pop("battery_level")
    if not values:
        return {"reason": "source_unavailable"}
    if "power" not in values and "voltage" in values and "current" in values:
        values["power"] = values["voltage"] * values["current"]
    return {**values, "updatedAt": datetime.now(timezone.utc).isoformat()}


class BatteryMonitor:
    def __init__(self):
        self.lock = Lock()
        self.worker = None
        self.stop = Event()
        self.closed = False
        self.data = {"reason": "connecting"}

    def read(self, enabled):
        with self.lock:
            if not enabled or self.closed:
                self.stop.set()
                self.data = {"reason": "connecting"}
                return {"reason": "disabled"}
            name = os.environ.get("BATTERY_BLE_NAME", "").strip()
            address = os.environ.get("BATTERY_BLE_ADDRESS", "").strip()
            if not (name or address):
                return {"reason": "not_configured"}
            if sys.version_info < (3, 12):
                return {"reason": "python_version"}
            if self.worker is None or not self.worker.is_alive():
                self.stop = Event()
                self.data = {"reason": "connecting"}
                self.worker = Thread(target=self.run, args=(name, address, self.stop), daemon=True)
                self.worker.start()
            return self.data

    def shutdown(self):
        with self.lock:
            self.closed = True
            self.stop.set()
            worker = self.worker
        if worker is None:
            return True
        worker.join(timeout=25)
        return not worker.is_alive()

    def run(self, name, address, stop):
        def publish(data):
            with self.lock:
                if not stop.is_set():
                    self.data = data

        try:
            asyncio.run(poll_battery(name, address, stop, publish))
        except ImportError:
            publish({"reason": "dependency_missing"})
            stop.wait()
