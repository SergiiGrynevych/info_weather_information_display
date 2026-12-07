"""Render the dashboard at 800x480 for a monochrome Waveshare 7.5-inch V2."""

import argparse
from contextlib import closing
from io import BytesIO
from pathlib import Path
import time


SIZE = (800, 480)


def capture(page, url):
    from PIL import Image

    response = page.goto(url, wait_until="load", timeout=30_000)
    if response is None or not response.ok:
        raise RuntimeError(f"Dashboard is unavailable: {url}")
    page.wait_for_load_state("networkidle", timeout=30_000)
    picture = page.locator("#display-picture img")
    bounds = picture.bounding_box() if picture.count() else None
    with Image.open(BytesIO(page.screenshot(animations="disabled"))) as screenshot:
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000/")
    parser.add_argument("--png", type=Path, help="Save the 1-bit frame to this file")
    parser.add_argument("--chromium", help="Path to a system Chromium executable")
    parser.add_argument("--interval", type=int, help="Repeat every N seconds (180 recommended for full refresh)")
    parser.add_argument("--driver", type=Path, help="Official monochrome Waveshare V2 Python driver")
    parser.add_argument("--spi", help="SPI device with hardware CS wired to the display")
    parser.add_argument("--gpiochip", help="Linux GPIO chip containing RST, DC and BUSY")
    parser.add_argument("--pins", type=int, nargs=3, metavar=("RST", "DC", "BUSY"),
                        help="GPIO line offsets, not physical header pin numbers")
    args = parser.parse_args()
    if not args.png and not args.driver:
        parser.error("Choose --png for a preview or --driver for physical output.")
    if args.driver and not (args.spi and args.gpiochip and args.pins):
        parser.error("Physical output requires --spi, --gpiochip and --pins.")
    if args.pins and (min(args.pins) < 0 or len(set(args.pins)) != 3):
        parser.error("Provide three distinct nonnegative GPIO line offsets.")
    if args.interval is not None and args.interval < 1:
        parser.error("--interval must be positive.")

    from playwright.sync_api import Error as BrowserError, sync_playwright

    if args.driver:
        from eink_waveshare import write_panel

    previous = None
    with sync_playwright() as playwright:
        with closing(playwright.chromium.launch(executable_path=args.chromium)) as browser:
            page = browser.new_page(
                viewport={"width": SIZE[0], "height": SIZE[1]}, device_scale_factor=1,
            )
            while True:
                try:
                    frame = capture(page, args.url)
                except (BrowserError, RuntimeError) as error:
                    if args.interval is None:
                        raise
                    print(f"Capture failed: {error}", flush=True)
                else:
                    pixels = frame.tobytes()
                    if pixels != previous:
                        if args.png:
                            frame.save(args.png, format="PNG")
                        if args.driver:
                            write_panel(frame, args.driver, args.spi, args.gpiochip, args.pins)
                        previous = pixels
                if args.interval is None:
                    break
                time.sleep(args.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
