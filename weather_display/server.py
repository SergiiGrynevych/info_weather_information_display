import hashlib
import json
import os
import signal
import socket
import sqlite3
import time
from contextlib import closing, suppress
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from .battery_ble import BatteryMonitor


PROJECT = Path(__file__).resolve().parent.parent
WEB_ROOT = PROJECT / "web"
INDEX = WEB_ROOT / "index.html"
REMINDERS_PAGE = WEB_ROOT / "reminders.html"
BATTERY_PAGE = WEB_ROOT / "battery.html"
REMINDERS_DB = PROJECT / "reminders.sqlite3"
LAYOUT_SCRIPT = WEB_ROOT / "js" / "reminder-layout.js"
LAYOUT_LIMITS = {
    "reminders-width": (23, 36, 27.5),
    "reminders-heading-size": (12, 26, 19),
    "reminders-text-size": (10, 24, 14),
}
DISPLAY_SWITCHES = ("battery-enabled", "battery-visible", "dark-theme", "picture-enabled")
PICTURE_TYPES = {"image/png", "image/jpeg", "image/webp"}
PICTURE_LIMIT = 5 * 1024 * 1024
ICONS = {
    f"/icons/{name}.svg": WEB_ROOT / "icons" / f"{name}.svg"
    for name in ("clear", "drone", "rocket", "unknown")
}
CURRENT = (
    "temperature_2m", "apparent_temperature", "relative_humidity_2m",
    "wind_speed_10m", "wind_direction_10m", "pressure_msl",
    "cloud_cover", "weather_code", "is_day",
)
FORECAST_DAYS = 2
WEATHER_URL = "https://api.open-meteo.com/v1/forecast?" + urlencode({
    "latitude": 50.4501,
    "longitude": 30.5234,
    "timezone": "Europe/Kyiv",
    "forecast_days": FORECAST_DAYS,
    "wind_speed_unit": "ms",
    "current": ",".join(CURRENT),
    "hourly": "temperature_2m,weather_code,is_day",
})
ALERT_REGION = "kyiv"
ALERT_REGION_NAME = "м. Київ"
ALERT_URL = f"https://tryvoha.online/api/v1/alerts/{ALERT_REGION}"


def read_json(url):
    request = Request(url, headers={"Accept": "application/json"})
    with urlopen(request, timeout=8) as response:
        return json.load(response)


def fetch_weather():
    data = read_json(WEATHER_URL)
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


def fetch_alert():
    data = read_json(ALERT_URL)
    if data["slug"] != ALERT_REGION or not isinstance(data["active"], bool):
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
    def __init__(self, fetch, interval, unavailable):
        self.fetch = fetch
        self.interval = interval
        self.unavailable = unavailable
        self.lock = Lock()
        self.expires = 0
        self.data = None

    def read(self):
        with self.lock:
            if time.monotonic() >= self.expires:
                try:
                    self.data = self.fetch()
                    if "reason" not in self.data:
                        self.data["updatedAt"] = datetime.now(timezone.utc).isoformat()
                    delay = self.interval
                except (OSError, ValueError, KeyError, IndexError, TypeError):
                    self.data = self.unavailable
                    delay = min(self.interval, 60)
                self.expires = time.monotonic() + delay
            return self.data


BATTERY_MONITOR = BatteryMonitor()
FEEDS = {
    "/api/weather": Feed(fetch_weather, 600, {"reason": "source_unavailable"}),
    "/api/alert": Feed(fetch_alert, 60, {
        "state": "unknown", "reason": "source_unavailable",
    }),
}


def reminders(action=None, value=None):
    with closing(sqlite3.connect(REMINDERS_DB)) as db, db:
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


def reminder_layout(updates=None):
    with closing(sqlite3.connect(REMINDERS_DB)) as db, db:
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
    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/battery":
            try:
                enabled = reminder_layout()["battery-enabled"]
            except sqlite3.Error:
                enabled = False
            data = BATTERY_MONITOR.read(enabled)
            self.respond(json.dumps(data).encode(), "application/json")
        elif path in FEEDS:
            data = FEEDS[path].read()
            self.respond(json.dumps(data).encode(), "application/json")
        elif path in ("/", "/index.html"):
            self.respond(INDEX.read_bytes(), "text/html; charset=utf-8")
        elif path == "/reminders":
            self.respond(REMINDERS_PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/battery":
            self.respond(BATTERY_PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path in ("/js/reminder-layout.js", "/reminder-layout.js"):
            self.respond(LAYOUT_SCRIPT.read_bytes(), "text/javascript; charset=utf-8")
        elif path == "/api/reminder-layout":
            self.layout_response()
        elif path == "/api/display-picture":
            try:
                with closing(sqlite3.connect(REMINDERS_DB)) as db:
                    picture = display_picture(db)
            except sqlite3.Error:
                return self.send_error(503, "Picture storage unavailable")
            if picture is None:
                return self.send_error(404)
            self.respond(picture[1], picture[0])
        elif path == "/api/reminders":
            self.reminder_response()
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
                "alertRegion": {"name": ALERT_REGION_NAME},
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
            with closing(sqlite3.connect(REMINDERS_DB)) as db, db:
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
            data = reminder_layout(updates)
        except sqlite3.Error:
            return self.send_error(503, "Layout storage unavailable")
        if updates and updates.get("battery-enabled") is False:
            BATTERY_MONITOR.read(False)
        self.respond(json.dumps(data).encode(), "application/json")

    def reminder_response(self, action=None, value=None):
        if action and not self.same_origin():
            return self.send_error(403)
        try:
            data = reminders(action, value)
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


def stop_server(_signum, _frame):
    raise KeyboardInterrupt


def main():
    host = os.environ.get("DISPLAY_HOST", "127.0.0.1")
    port = int(os.environ.get("DISPLAY_PORT", "8000"))
    with ThreadingHTTPServer((host, port), DisplayHandler) as server:
        signal.signal(signal.SIGTERM, stop_server)
        print(f"Display: http://{host}:{port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if not BATTERY_MONITOR.shutdown():
                print("Battery Bluetooth disconnect did not finish before shutdown.", flush=True)


if __name__ == "__main__":
    main()
