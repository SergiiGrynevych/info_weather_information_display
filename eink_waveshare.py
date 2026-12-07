"""Connect the Waveshare 7.5-inch V2 driver to Linux SPI and GPIO."""

from contextlib import suppress
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import re
import sys
import time
from types import ModuleType


def write_panel(frame, driver_path, spi_path, chip_path, pins):
    import gpiod
    from gpiod.line import Direction, Value
    import spidev

    driver_path = driver_path.resolve()
    if driver_path.name not in {"epd7in5_V2.py", "epd7in5_V2_old.py"}:
        raise ValueError("Select the official monochrome Waveshare 7.5-inch V2 driver.")
    spi_path = Path(spi_path).resolve()
    device = re.fullmatch(r"spidev(\d+)\.(\d+)", spi_path.name)
    if device is None or not spi_path.is_char_device():
        raise ValueError(f"Invalid SPI device: {spi_path}")
    reset, data_command, busy = pins
    settings = {
        reset: gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.ACTIVE),
        data_command: gpiod.LineSettings(direction=Direction.OUTPUT),
        busy: gpiod.LineSettings(direction=Direction.INPUT),
    }
    spi = spidev.SpiDev()
    with gpiod.request_lines(chip_path, consumer="weather-display", config=settings) as lines:
        spi.open(*map(int, device.groups()))
        try:
            spi.max_speed_hz = 4_000_000
            spi.mode = 0
            deadline = None

            def read_line(pin):
                nonlocal deadline
                idle = lines.get_value(pin) == Value.ACTIVE
                if idle:
                    deadline = None
                elif deadline is None:
                    deadline = time.monotonic() + 30
                elif time.monotonic() > deadline:
                    raise TimeoutError("Waveshare BUSY stayed low; check the panel and wiring.")
                if not idle:
                    time.sleep(0.01)
                return int(idle)

            def write_line(pin, value):
                # Chip select is driven by SPI1 on physical pin 24.
                if pin is not None:
                    lines.set_value(pin, Value.ACTIVE if value else Value.INACTIVE)

            package = ModuleType("_waveshare_display")
            package.__path__ = []
            config = ModuleType("_waveshare_display.epdconfig")
            config.RST_PIN, config.DC_PIN, config.BUSY_PIN = pins
            config.CS_PIN = None
            config.SPI = spi
            config.spi_writebyte = spi.writebytes
            config.spi_writebyte2 = spi.writebytes2
            config.digital_read = read_line
            config.digital_write = write_line
            config.delay_ms = lambda milliseconds: time.sleep(milliseconds / 1000)
            config.module_init = lambda: 0
            config.module_exit = lambda *args, **kwargs: None
            sys.modules[package.__name__] = package
            sys.modules[config.__name__] = config
            try:
                spec = spec_from_file_location("_waveshare_display.panel", driver_path)
                driver = module_from_spec(spec)
                spec.loader.exec_module(driver)
                panel = driver.EPD()
                if (panel.width, panel.height) != frame.size:
                    raise ValueError("The selected driver does not match the 800x480 frame.")
                if panel.init() != 0:
                    raise RuntimeError("Waveshare initialization failed.")
                try:
                    panel.display(panel.getbuffer(frame))
                except BaseException:
                    with suppress(Exception):
                        panel.sleep()
                    raise
                else:
                    panel.sleep()
            finally:
                sys.modules.pop(config.__name__, None)
                sys.modules.pop(package.__name__, None)
        finally:
            spi.close()
