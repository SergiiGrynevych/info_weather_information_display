import argparse
import hashlib
import json
import logging
import re
import signal
import socket
import sqlite3
import time
from contextlib import closing, suppress
from datetime import datetime, timezone
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from math import isfinite
from pathlib import Path
from stat import S_IMODE
from tempfile import NamedTemporaryFile
from threading import Lock, Thread
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from .battery_ble import BatteryMonitor
from .config import add_config_argument, config_path, load_config, parse_config
from .power_schedule import (
    ADDRESS_STEPS, GROUP_PATTERN, YASNO,
    address_request, address_response, schedule_response,
)


PROJECT = Path(__file__).resolve().parent.parent
WEB_ROOT = PROJECT / "web"
INDEX = WEB_ROOT / "index.html"
REMINDERS_PAGE = WEB_ROOT / "reminders.html"
BATTERY_PAGE = WEB_ROOT / "battery.html"
LAYOUT_SCRIPT = WEB_ROOT / "js" / "reminder-layout.js"
LAYOUT_LIMITS = {
    "reminders-width": (23, 36, 27.5),
    "reminders-heading-size": (12, 26, 19),
    "reminders-text-size": (10, 24, 14),
}
DISPLAY_SWITCHES = ("battery-enabled", "battery-visible", "dark-theme", "auto-theme", "picture-enabled", "power-grid-visible")
PICTURE_TYPES = {"image/png", "image/jpeg", "image/webp"}
PICTURE_LIMIT = 5 * 1024 * 1024
ICONS = {
    f"/icons/{name}.svg": WEB_ROOT / "icons" / f"{name}.svg"
    for name in ("clear", "drone", "rocket", "unknown")
}
POLL_ENDPOINTS = {
    "/api/alert", "/api/battery", "/api/location", "/api/power", "/api/reminder-layout", "/api/reminders", "/api/weather",
}
LOCATION_FIELDS = {"weather": ("latitude", "longitude"), "alerts": ("region", "name")}
CURRENT = (
    "temperature_2m", "apparent_temperature", "relative_humidity_2m",
    "wind_speed_10m", "wind_direction_10m", "pressure_msl",
    "cloud_cover", "weather_code", "is_day",
)
FORECAST_DAYS = 2


def read_json(url, timeout):
    request = Request(url, headers={"Accept": "application/json"})
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)


def public_location(settings):
    return {section: {key: settings[section][key] for key in keys} for section, keys in LOCATION_FIELDS.items()}


def validate_location(data):
    if not isinstance(data, dict) or data.keys() != LOCATION_FIELDS.keys():
        raise ValueError("Invalid location sections")
    for section, keys in LOCATION_FIELDS.items():
        if not isinstance(data[section], dict) or data[section].keys() != set(keys):
            raise ValueError("Invalid location fields")
    weather, alerts = data["weather"], data["alerts"]
    for key, limit in (("latitude", 90), ("longitude", 180)):
        value = weather[key]
        if type(value) not in (int, float) or not -limit <= value <= limit or not isfinite(value):
            raise ValueError(f"Invalid {key}")
    region, name = alerts["region"], alerts["name"]
    if not isinstance(region, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", region):
        raise ValueError("Invalid alert region")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or not name.isprintable():
        raise ValueError("Invalid alert region name")
    return {"weather": weather, "alerts": {"region": region, "name": name.strip()}}


def write_config(path, data):
    mode = S_IMODE(path.stat().st_mode)
    stream = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        temporary.chmod(mode)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def fetch_weather(settings):
    query = urlencode({
        "latitude": settings["latitude"], "longitude": settings["longitude"],
        "timezone": "Europe/Kyiv", "forecast_days": FORECAST_DAYS, "wind_speed_unit": "ms",
        "current": ",".join(CURRENT), "hourly": "temperature_2m,weather_code,is_day",
    })
    data = read_json(f"https://api.open-meteo.com/v1/forecast?{query}", settings["timeout_seconds"])
    current = {field: data["current"][field] for field in CURRENT}
    hourly = data["hourly"]
    forecast = [
        {"time": stamp, **{field: hourly[field][i] for field in
                           ("temperature_2m", "weather_code", "is_day")}}
        for i, stamp in enumerate(hourly["time"])
        if stamp[11:16] in FORECAST_HOURS
    ]
    if len(forecast) != FORECAST_DAYS * len(FORECAST_HOURS):
        raise ValueError("Incomplete forecast")
    return {"current": current, "forecast": forecast}


FORECAST_HOURS = {f"{hour:02d}:00" for hour in range(0, 24, 3)}


def fetch_alert(settings):
    region = settings["region"]
    data = read_json(f"https://tryvoha.online/api/v1/alerts/{region}", settings["timeout_seconds"])
    if data["slug"] != region or not isinstance(data["active"], bool):
        raise ValueError("Invalid regional alert response")
    level = data["level"]
    if data["active"]:
        if not isinstance(level, str) or not level.strip():
            return {"state": "other"}
        state = {"red": "active", "yellow": "warning"}.get(level)
        if state is None:
            return {"state": "other", "type": level.strip()}
    else:
        active_anywhere = data["active_anywhere"]
        if not isinstance(active_anywhere, bool) or level is not None:
            raise ValueError("Invalid regional alert status")
        state = "partial" if active_anywhere else "clear"
    return {"state": state}


class Feed:
    def __init__(self, fetch, settings, policy, unavailable, *, keep_last=False):
        self.name = fetch.__name__
        self.fetch = partial(fetch, settings)
        self.interval = settings["refresh_seconds"]
        self.client_poll = settings["client_poll_seconds"]
        self.retry = min(self.interval, policy["retry_seconds"])
        self.slow_request = max(settings["timeout_seconds"], policy["slow_request_seconds"])
        self.unavailable = unavailable
        self.keep_last = keep_last
        self.lock = Lock()
        self.expires = 0
        self.data = {**unavailable, "reason": "loading"}
        self.refresh_started = None

    def read(self):
        with self.lock:
            now = time.monotonic()
            if self.refresh_started is None and now >= self.expires:
                worker = Thread(target=self.refresh, name=self.name, daemon=True)
                try:
                    worker.start()
                except RuntimeError:
                    logging.exception("Could not start %s", worker.name)
                    self.failure("internal_error")
                    self.expires = time.monotonic() + self.retry
                else:
                    self.refresh_started = now
            if self.refresh_started is None:
                return {**self.data, "pollAfterSeconds": max(1, min(self.client_poll, self.expires - now))}
            if now - self.refresh_started > self.slow_request:
                data = self.data if self.keep_last else self.unavailable
                return {**data, "reason": "timeout", "refreshing": True}
            return {**self.data, "refreshing": True}

    def failure(self, reason):
        data = self.data if self.keep_last else self.unavailable
        self.data = {**data, "reason": reason}

    def refresh(self):
        try:
            data = {**self.fetch(), "updatedAt": datetime.now(timezone.utc).isoformat()}
        except Exception as error:
            if isinstance(error, TimeoutError) or (
                isinstance(error, URLError) and isinstance(error.reason, TimeoutError)
            ):
                reason = "timeout"
            elif isinstance(error, HTTPError):
                reason = "http_error"
            elif isinstance(error, OSError):
                reason = "source_unavailable"
            elif isinstance(error, (ValueError, KeyError, IndexError, TypeError)):
                reason = "invalid_data"
            else:
                reason = "internal_error"
            logging.exception("Feed %s failed (%s)", self.name, reason)
            with self.lock:
                self.failure(reason)
                self.expires = time.monotonic() + self.retry
                self.refresh_started = None
        else:
            with self.lock:
                self.data = data
                self.expires = time.monotonic() + self.interval
                self.refresh_started = None


def fetch_power(settings):
    url = f"{YASNO}/regions/{settings['region_id']}/dsos/{settings['dso_id']}/planned-outages"
    groups = read_json(url, settings["timeout_seconds"])
    if not isinstance(groups, dict) or not any(
        GROUP_PATTERN.fullmatch(group) and isinstance(schedule, dict)
        for group, schedule in groups.items()
    ):
        raise ValueError("Invalid YASNO schedule")
    return {"groups": groups}


def reminders(db_path, action=None, value=None):
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL)")
        if action == "add":
            db.execute("INSERT INTO reminders (text) VALUES (?)", (value,))
        elif action == "edit":
            item_id, text = value
            cursor = db.execute("UPDATE reminders SET text = ? WHERE id = ?", (text, item_id))
            if cursor.rowcount == 0:
                raise LookupError(item_id)
        elif action == "delete":
            db.execute("DELETE FROM reminders WHERE id = ?", (value,))
        rows = db.execute("SELECT id, text FROM reminders ORDER BY id DESC")
        return [{"id": row[0], "text": row[1]} for row in rows]


def reminder_layout(db_path, updates=None):
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS reminder_layout (name TEXT PRIMARY KEY, value REAL NOT NULL)")
        if updates:
            db.executemany(
                "INSERT INTO reminder_layout VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                updates.items(),
            )
        stored = dict(db.execute("SELECT name, value FROM reminder_layout"))
        picture = display_picture(db, "revision")
        return {
            **{name: stored.get(name, limits[2]) for name, limits in LAYOUT_LIMITS.items()},
            **{name: bool(stored.get(name, False)) for name in DISPLAY_SWITCHES},
            "pictureRevision": picture[0] if picture else None,
        }


def power_group(db_path, group=None):
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS power_schedule (id INTEGER PRIMARY KEY, group_code TEXT NOT NULL)")
        if group is not None:
            db.execute("INSERT OR REPLACE INTO power_schedule VALUES (1, ?)", (group,))
        row = db.execute("SELECT group_code FROM power_schedule WHERE id = 1").fetchone()
        return row[0] if row else ""


def display_picture(db, fields="content_type, body"):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'display_picture'").fetchone():
        return None
    return db.execute(f"SELECT {fields} FROM display_picture WHERE id = 1").fetchone()


def picture_matches(content_type, body):
    if content_type == "image/png":
        return body.startswith(b"\x89PNG\r\n\x1a\n")
    if content_type == "image/jpeg":
        return body.startswith(b"\xff\xd8\xff")
    return body.startswith(b"RIFF") and body[8:12] == b"WEBP"


class DisplayHandler(BaseHTTPRequestHandler):
    def log_request(self, code="-", size="-"):
        if self.command == "GET" and code == 200 and urlsplit(self.path).path in POLL_ENDPOINTS:
            return
        super().log_request(code, size)

    def do_GET(self):
        url = urlsplit(self.path)
        path = url.path
        if path == "/api/battery":
            try:
                enabled = reminder_layout(self.server.db_path)["battery-enabled"]
            except sqlite3.Error:
                logging.exception("Could not read battery settings")
                self.server.battery.read(False)
                data = {"reason": "storage_unavailable"}
            else:
                data = self.server.battery.read(enabled)
            data = {**data, "pollAfterSeconds": self.server.settings["battery"]["refresh_seconds"]}
            self.respond(json.dumps(data).encode(), "application/json")
        elif path in self.server.feeds:
            data = self.server.read_location_feed(path)
            self.respond(json.dumps(data).encode(), "application/json")
        elif path == "/api/location":
            data = self.server.location()
            self.respond(json.dumps(data).encode(), "application/json")
        elif path in ("/", "/index.html"):
            self.respond(INDEX.read_bytes(), "text/html; charset=utf-8")
        elif path == "/reminders":
            self.respond(REMINDERS_PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/battery":
            self.respond(BATTERY_PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path in ("/js/reminder-layout.js", "/reminder-layout.js"):
            self.respond(LAYOUT_SCRIPT.read_bytes(), "text/javascript; charset=utf-8")
        elif path == "/js/power-settings.js":
            self.respond((WEB_ROOT / "js" / "power-settings.js").read_bytes(), "text/javascript; charset=utf-8")
        elif path == "/api/reminder-layout":
            self.layout_response()
        elif path == "/api/display-picture":
            try:
                with closing(sqlite3.connect(self.server.db_path)) as db:
                    picture = display_picture(db)
            except sqlite3.Error:
                return self.send_error(503, "Picture storage unavailable")
            if picture is None:
                return self.send_error(404)
            self.respond(picture[1], picture[0])
        elif path == "/api/reminders":
            self.reminder_response()
        elif path == "/api/power":
            try:
                group = power_group(self.server.db_path)
            except sqlite3.Error:
                return self.send_error(503)
            data = {"group": "", "days": []}
            if group:
                feed = self.server.power_feed.read()
                data = schedule_response(feed["groups"], group)
                if data["days"] and "updatedAt" in feed:
                    data["updatedAt"] = feed["updatedAt"]
                if "reason" in feed:
                    data["reason"] = feed["reason"]
                if feed.get("refreshing"):
                    data["refreshing"] = True
                if "pollAfterSeconds" in feed:
                    data["pollAfterSeconds"] = feed["pollAfterSeconds"]
            else:
                data["pollAfterSeconds"] = self.server.settings["yasno"]["client_poll_seconds"]
            data["addressTimeoutSeconds"] = self.server.settings["yasno"]["timeout_seconds"]
            self.respond(json.dumps(data).encode(), "application/json")
        elif path.removeprefix("/api/power/") in ADDRESS_STEPS and path.startswith("/api/power/"):
            self.power_address(path.removeprefix("/api/power/"), url.query)
        elif path == "/api/display":
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                try:
                    probe.connect(("192.0.2.1", 9))
                    host = probe.getsockname()[0]
                except OSError:
                    host = "127.0.0.1"
            bound_host, port = self.server.server_address
            if bound_host not in ("0.0.0.0", "127.0.0.1"):
                host = bound_host
            self.respond(json.dumps({
                "remindersUrl": f"http://{host}:{port}/reminders",
                "alertRegion": {"name": self.server.settings["alerts"]["name"]},
            }).encode(), "application/json")
        elif path in ICONS:
            self.respond(ICONS[path].read_bytes(), "image/svg+xml")
        else:
            self.send_error(404)

    def do_POST(self):
        if urlsplit(self.path).path != "/api/reminders":
            return self.send_error(404)
        self.write_reminder("add")

    def do_PUT(self):
        path = urlsplit(self.path).path
        if path == "/api/power":
            return self.write_power_group()
        if path == "/api/location":
            return self.write_location()
        if path == "/api/display-picture":
            return self.write_picture()
        if path == "/api/reminder-layout":
            if not self.same_origin():
                return self.send_error(403)
            if self.headers.get_content_type() != "application/json":
                return self.send_error(415)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 1024:
                    raise ValueError
                updates = json.loads(self.rfile.read(length))
                if not isinstance(updates, dict) or not updates:
                    raise ValueError
                for name, value in updates.items():
                    if name in DISPLAY_SWITCHES:
                        if type(value) is not bool:
                            raise ValueError
                        continue
                    minimum, maximum, _ = LAYOUT_LIMITS[name]
                    step = 2 if name == "reminders-width" else 1
                    if type(value) not in (int, float) or not minimum <= value <= maximum or value * step % 1:
                        raise ValueError
            except (KeyError, ValueError):
                return self.send_error(400)
            return self.layout_response(updates)
        item_id = self.reminder_id()
        if item_id is not None:
            self.write_reminder("edit", item_id)

    def write_location(self):
        if not self.same_origin():
            return self.send_error(403)
        if self.headers.get_content_type() != "application/json":
            return self.send_error(415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 2048:
                raise ValueError("Invalid location request size")
            updates = validate_location(json.loads(self.rfile.read(length)))
        except (ValueError, RecursionError):
            return self.send_error(400, "Invalid location settings")
        try:
            data = self.server.update_location(updates)
        except (OSError, ValueError):
            logging.exception("Could not save location settings")
            return self.send_error(503, "Location settings could not be saved")
        self.respond(json.dumps(data).encode(), "application/json")

    def power_address(self, step, query):
        settings = self.server.settings["yasno"]
        try:
            url = address_request(step, parse_qs(query, max_num_fields=6), settings)
        except (KeyError, ValueError):
            return self.send_error(400)
        try:
            result = address_response(step, read_json(url, settings["timeout_seconds"]))
        except (OSError, ValueError, KeyError, TypeError):
            return self.send_error(503, "Address lookup unavailable")
        self.respond(json.dumps(result).encode(), "application/json")

    def write_power_group(self):
        if not self.same_origin():
            return self.send_error(403)
        if self.headers.get_content_type() != "application/json":
            return self.send_error(415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 128:
                raise ValueError
            group = json.loads(self.rfile.read(length))["group"]
            if not isinstance(group, str) or (group and not GROUP_PATTERN.fullmatch(group)):
                raise ValueError
            result = power_group(self.server.db_path, group)
        except (ValueError, KeyError, TypeError):
            return self.send_error(400)
        except sqlite3.Error:
            return self.send_error(503)
        self.respond(json.dumps({"group": result}).encode(), "application/json")

    def write_picture(self):
        if not self.same_origin():
            return self.send_error(403)
        content_type = self.headers.get_content_type()
        if content_type not in PICTURE_TYPES:
            return self.send_error(415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.send_error(400)
        if not 0 < length <= PICTURE_LIMIT:
            return self.send_error(413)
        body = self.rfile.read(length)
        if len(body) != length or not picture_matches(content_type, body):
            return self.send_error(400, "Invalid picture")
        revision = hashlib.sha256(body).hexdigest()
        try:
            with closing(sqlite3.connect(self.server.db_path)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS display_picture (id INTEGER PRIMARY KEY, content_type TEXT NOT NULL, body BLOB NOT NULL, revision TEXT NOT NULL)")
                db.execute("INSERT OR REPLACE INTO display_picture VALUES (1, ?, ?, ?)", (content_type, body, revision))
        except sqlite3.Error:
            return self.send_error(503, "Picture storage unavailable")
        self.respond(json.dumps({"pictureRevision": revision}).encode(), "application/json")

    def write_reminder(self, action, item_id=None):
        if self.headers.get_content_type() != "application/json":
            return self.send_error(415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                return self.send_error(400)
            data = json.loads(self.rfile.read(length))
            value = data["text"].strip()
            if not 1 <= len(value) <= 100:
                return self.send_error(400, "Text must contain 1 to 100 characters")
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.send_error(400)
        self.reminder_response(action, value if item_id is None else (item_id, value))

    def do_DELETE(self):
        item_id = self.reminder_id()
        if item_id is not None:
            self.reminder_response("delete", item_id)

    def reminder_id(self):
        path = urlsplit(self.path).path
        prefix, _, item_id = path.rpartition("/")
        if prefix != "/api/reminders" or not item_id.isascii() or not item_id.isdecimal():
            self.send_error(404)
            return None
        if len(item_id) > 19 or int(item_id) > 2**63 - 1:
            self.send_error(400)
            return None
        return int(item_id)

    def same_origin(self):
        return self.headers.get("Origin") in (None, f"http://{self.headers.get('Host')}")

    def layout_response(self, updates=None):
        try:
            data = reminder_layout(self.server.db_path, updates)
        except sqlite3.Error:
            return self.send_error(503, "Layout storage unavailable")
        if updates and updates.get("battery-enabled") is False:
            self.server.battery.read(False)
        self.respond(json.dumps(data).encode(), "application/json")

    def reminder_response(self, action=None, value=None):
        if action and not self.same_origin():
            return self.send_error(403)
        try:
            data = reminders(self.server.db_path, action, value)
        except LookupError:
            return self.send_error(404, "Reminder not found")
        except sqlite3.Error:
            return self.send_error(503, "Reminders storage unavailable")
        self.respond(json.dumps(data).encode(), "application/json", 201 if action == "add" else 200)

    def respond(self, body, content_type, status=200):
        # A browser can close the connection while refreshing or leaving a page.
        with suppress(ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)


class DisplayServer(ThreadingHTTPServer):
    def __init__(self, address, settings, db_path, config_file):
        self.settings = settings
        self.db_path = db_path
        self.config_file = config_file.resolve()
        self.location_lock = Lock()
        self.battery = BatteryMonitor(settings["battery"])
        policy = settings["feeds"]
        self.power_feed = Feed(fetch_power, settings["yasno"], policy, {"groups": {}}, keep_last=True)
        self.feeds = {
            "/api/weather": Feed(fetch_weather, settings["weather"], policy, {}),
            "/api/alert": Feed(fetch_alert, settings["alerts"], policy, {"state": "unknown"}),
        }
        super().__init__(address, DisplayHandler)

    def location(self):
        with self.location_lock:
            return public_location(self.settings)

    def read_location_feed(self, path):
        with self.location_lock:
            data = self.feeds[path].read()
            if path == "/api/alert":
                data["regionName"] = self.settings["alerts"]["name"]
            return data

    def update_location(self, updates):
        with self.location_lock:
            saved = load_config(self.config_file)
            if public_location(saved) != updates:
                for section, values in updates.items():
                    saved[section].update(values)
                write_config(self.config_file, saved)

            previous = public_location(self.settings)
            for section, values in updates.items():
                self.settings[section] = {**self.settings[section], **values}
            policy = self.settings["feeds"]
            if previous["weather"] != updates["weather"]:
                self.feeds["/api/weather"] = Feed(fetch_weather, self.settings["weather"], policy, {})
            if previous["alerts"]["region"] != updates["alerts"]["region"]:
                self.feeds["/api/alert"] = Feed(fetch_alert, self.settings["alerts"], policy, {"state": "unknown"})
            return public_location(self.settings)


def stop_server(_signum, _frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description="Run the weather dashboard server")
    add_config_argument(parser)
    args = parser.parse_args()
    settings = parse_config(parser, args.config)
    server_settings = settings["server"]
    host, port = server_settings["host"], server_settings["port"]
    db_path = config_path(args.config, server_settings["database"])
    with DisplayServer((host, port), settings, db_path, args.config) as server:
        signal.signal(signal.SIGTERM, stop_server)
        print(f"Display: http://{host}:{port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if not server.battery.shutdown():
                print("Battery Bluetooth disconnect did not finish before shutdown.", flush=True)


if __name__ == "__main__":
    main()
