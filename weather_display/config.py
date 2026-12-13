"""Read shared deployment settings for the dashboard and Waveshare renderer."""

import argparse
import json
from math import isfinite
from pathlib import Path


DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config.json"
DEFAULT_SPLASH_SECONDS = 6


def add_config_argument(parser):
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG,
                        help="Path to the JSON configuration (default: project config.json)")


def load_config(path):
    try:
        with path.open(encoding="utf-8-sig") as source:
            data = json.load(source)
        for section, names in {
            "server": ("host", "database"),
            "alerts": ("region", "name"),
            "battery": ("name", "address"),
            "eink": ("spi", "gpiochip"),
        }.items():
            for name in names:
                value = data[section][name]
                if not isinstance(value, str) or (section != "battery" and not value.strip()):
                    raise ValueError(f"{section}.{name} must be a string")
        for name in ("url", "driver", "browser_cache", "chromium"):
            value = data["eink"][name]
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"eink.{name} must be a nonempty string or null")
        for section, names in {
            "weather": ("timeout_seconds", "refresh_seconds", "client_poll_seconds"),
            "alerts": ("timeout_seconds", "refresh_seconds", "client_poll_seconds"),
            "yasno": ("timeout_seconds", "refresh_seconds", "client_poll_seconds"),
            "feeds": ("retry_seconds", "slow_request_seconds"),
            "battery": ("scan_timeout_seconds", "read_timeout_seconds", "disconnect_timeout_seconds",
                        "refresh_seconds", "retry_seconds"),
            "eink": ("browser_timeout_seconds", "capture_timeout_seconds", "retry_seconds", "busy_timeout_seconds"),
        }.items():
            for name in names:
                value = data[section][name]
                if type(value) not in (int, float) or not isfinite(value) or value <= 0:
                    raise ValueError(f"{section}.{name} must be a positive number")
        for section, names in {
            "server": ("port",),
            "yasno": ("region_id", "dso_id"),
            "eink": ("interval_seconds", "full_refresh_every", "spi_speed_hz"),
        }.items():
            for name in names:
                value = data[section][name]
                if type(value) is not int or value <= 0:
                    raise ValueError(f"{section}.{name} must be a positive integer")
        for name, limit in (("latitude", 90), ("longitude", 180)):
            value = data["weather"][name]
            if type(value) not in (int, float) or not -limit <= value <= limit:
                raise ValueError(f"weather.{name} must be between {-limit} and {limit}")
        if data["server"]["port"] > 65535:
            raise ValueError("server.port must be at most 65535")
        if type(data["eink"]["partial_refresh"]) is not bool:
            raise ValueError("eink.partial_refresh must be true or false")
        splash = data["eink"].get("splash_seconds", DEFAULT_SPLASH_SECONDS)
        if type(splash) not in (int, float) or not isfinite(splash) or splash < 0:
            raise ValueError("eink.splash_seconds must be a nonnegative number")
        pins = [data["eink"]["pins"][name] for name in ("reset", "data_command", "busy")]
        if any(type(pin) is not int or pin < 0 for pin in pins) or len(set(pins)) != 3:
            raise ValueError("eink.pins must contain distinct nonnegative GPIO offsets")
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as error:
        raise ValueError(f"Configuration {path}: {error}") from error
    return data


def parse_config(parser: argparse.ArgumentParser, path: Path):
    try:
        return load_config(path)
    except ValueError as error:
        parser.error(str(error))


def config_path(config_file, value):
    """Resolve relative paths against the configuration file's directory."""
    return config_file.absolute().parent / Path(value).expanduser()
