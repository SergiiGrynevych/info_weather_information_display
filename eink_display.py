"""Render the dashboard at 800x480 for a monochrome Waveshare 7.5-inch V2."""

import argparse
from contextlib import ExitStack, closing
from io import BytesIO
import os
from pathlib import Path
import time

from weather_display.config import add_config_argument, config_path, parse_config


SIZE = (800, 480)


def open_dashboard(page, url, timeout):
    print(f"Opening dashboard: {url}", flush=True)
    response = page.goto(url, wait_until="domcontentloaded", timeout=timeout)
    if response is None or not response.ok:
        raise RuntimeError(f"Dashboard is unavailable: {url}")


def capture(page, timeout):
    from PIL import Image

    picture = page.locator("#display-picture img")
    bounds = picture.bounding_box(timeout=timeout) if picture.count() else None
    with Image.open(BytesIO(page.screenshot(animations="disabled", timeout=timeout))) as screenshot:
        if screenshot.size != SIZE:
            raise RuntimeError(f"Expected {SIZE}, got {screenshot.size}")
        grayscale = screenshot.convert("L")
    frame = grayscale.point(lambda value: 255 if value >= 128 else 0, mode="1")
    if bounds:
        left = max(0, round(bounds["x"]))
        top = max(0, round(bounds["y"]))
        right = min(SIZE[0], round(bounds["x"] + bounds["width"]))
        bottom = min(SIZE[1], round(bounds["y"] + bounds["height"]))
        if left < right and top < bottom:
            photo = grayscale.crop((left, top, right, bottom))
            frame.paste(photo.convert("1", dither=Image.Dither.FLOYDSTEINBERG), (left, top))
    return frame


def error_frame(last_frame, message):
    from PIL import Image, ImageDraw, ImageFont

    frame = last_frame.copy() if last_frame else Image.new("1", SIZE, 1)
    draw = ImageDraw.Draw(frame)
    bottom = SIZE[1] - 4
    draw.rectangle((8, bottom - 33, SIZE[0] - 8, bottom), fill=1, outline=0, width=2)
    draw.text((17, bottom - 27), message, fill=0, font=ImageFont.load_default(size=18))
    return frame


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_config_argument(parser)
    parser.add_argument("--url")
    parser.add_argument("--png", type=Path, help="Save the 1-bit frame to this file")
    parser.add_argument("--chromium", help="Path to a system Chromium executable")
    parser.add_argument("--interval", type=int, help="Repeat every N seconds (180 recommended for full refresh)")
    parser.add_argument("--partial", action=argparse.BooleanOptionalAction,
                        help="Use partial panel refreshes between full ones")
    parser.add_argument("--full-refresh-every", type=int, help="Partial updates between full refreshes")
    parser.add_argument("--driver", type=Path, help="Official monochrome Waveshare V2 Python driver")
    parser.add_argument("--spi", help="SPI device with hardware CS wired to the display")
    parser.add_argument("--gpiochip", help="Linux GPIO chip containing RST, DC and BUSY")
    parser.add_argument("--pins", type=int, nargs=3, metavar=("RST", "DC", "BUSY"),
                        help="GPIO line offsets, not physical header pin numbers")
    args = parser.parse_args()
    config = parse_config(parser, args.config)
    settings = config["eink"]
    if args.png is None and args.driver is None:
        if settings["driver"]:
            args.driver = config_path(args.config, settings["driver"])
        if args.interval is None:
            args.interval = settings["interval_seconds"]
        if args.partial is None:
            args.partial = settings["partial_refresh"]
    if args.url is None:
        server = config["server"]
        host = "127.0.0.1" if server["host"] == "0.0.0.0" else server["host"]
        args.url = settings["url"] or f"http://{host}:{server['port']}/"
    if args.chromium is None and settings["chromium"]:
        args.chromium = str(config_path(args.config, settings["chromium"]))
    args.spi = args.spi or settings["spi"]
    args.gpiochip = args.gpiochip or settings["gpiochip"]
    args.pins = args.pins or [settings["pins"][pin] for pin in ("reset", "data_command", "busy")]
    if args.full_refresh_every is None:
        args.full_refresh_every = settings["full_refresh_every"]
    if not args.png and not args.driver:
        parser.error("Choose --png for a preview or --driver for physical output.")
    if args.pins and (min(args.pins) < 0 or len(set(args.pins)) != 3):
        parser.error("Provide three distinct nonnegative GPIO line offsets.")
    if args.interval is not None and args.interval < 1:
        parser.error("--interval must be positive.")
    if args.partial and not (args.driver and args.interval):
        parser.error("--partial requires --driver and --interval.")
    if args.full_refresh_every < 1:
        parser.error("--full-refresh-every must be positive.")

    if settings["browser_cache"] and args.chromium is None:
        # Playwright reads its browser directory from the child process environment.
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(config_path(args.config, settings["browser_cache"]))
    from playwright.sync_api import Error as BrowserError, sync_playwright

    if args.driver:
        from eink_waveshare import partial_output, write_panel

    previous = None
    last_frame = None
    page = None
    browser_timeout = 1000 * settings["browser_timeout_seconds"]
    capture_timeout = 1000 * settings["capture_timeout_seconds"]
    hardware = {"speed_hz": settings["spi_speed_hz"], "busy_timeout": settings["busy_timeout_seconds"]}
    with ExitStack() as stack, ExitStack() as browser_stack:
        refresh = stack.enter_context(partial_output(
            args.driver, args.spi, args.gpiochip, args.pins, args.full_refresh_every, **hardware,
        )) if args.partial else None
        while True:
            started = time.monotonic()
            failure = None
            try:
                if page is None:
                    failure = "Chromium failed to start"
                    print("Starting Chromium...", flush=True)
                    playwright = browser_stack.enter_context(sync_playwright())
                    browser = browser_stack.enter_context(closing(playwright.chromium.launch(
                        executable_path=args.chromium, timeout=browser_timeout,
                    )))
                    page = browser.new_page(viewport={"width": SIZE[0], "height": SIZE[1]}, device_scale_factor=1)
                    failure = "Dashboard server is unavailable"
                    open_dashboard(page, args.url, browser_timeout)
                elif not args.partial:
                    failure = "Dashboard server is unavailable"
                    open_dashboard(page, args.url, browser_timeout)
                failure = "Chromium could not capture the dashboard"
                frame = capture(page, capture_timeout)
            except (BrowserError, RuntimeError, OSError) as error:
                if args.interval is None:
                    raise
                print(f"{failure}: {error}", flush=True)
                try:
                    browser_stack.close()
                except (BrowserError, OSError) as close_error:
                    print(f"Chromium cleanup failed: {close_error}", flush=True)
                page = None
                frame = error_frame(last_frame, f"{failure}. Retrying...")
            else:
                failure = None
                last_frame = frame
            pixels = frame.tobytes()
            if pixels != previous:
                if args.png:
                    try:
                        frame.save(args.png, format="PNG")
                    except OSError as error:
                        if not args.driver or args.interval is None:
                            raise
                        print(f"Could not save preview: {error}", flush=True)
                    else:
                        print(f"Preview saved: {args.png}", flush=True)
                if refresh:
                    mode = refresh(frame)
                    print(f"{mode} panel refresh completed.", flush=True)
                elif args.driver:
                    print(f"Sending frame to {args.spi}...", flush=True)
                    write_panel(frame, args.driver, args.spi, args.gpiochip, args.pins, **hardware)
                    print("Panel refresh completed.", flush=True)
                previous = pixels
            if args.interval is None:
                break
            interval = max(args.interval, settings["retry_seconds"]) if failure else args.interval
            time.sleep(max(0, interval - (time.monotonic() - started)))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
