"""Install the dashboard as a systemd service on the Orange Pi."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


SERVICE_NAME = "weather-display.service"
PROJECT = Path(__file__).resolve().parent.parent


def unit_arg(value):
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return '"' + escaped.replace("\n", "\\n").replace("\r", "\\r") + '"'


def service_unit(uid, python, project):
    return f"""[Unit]
Description=Weather and reminders dashboard
Wants=network-online.target
After=network-online.target bluetooth.target

[Service]
Type=simple
User={uid}
Environment=DISPLAY_HOST=0.0.0.0
Environment=DISPLAY_PORT=8000
Environment=BATTERY_BLE_NAME=PC-5864
ExecStart=:{unit_arg(python)} -u {unit_arg(project / "main.py")}
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--print", action="store_true", dest="print_only",
                        help="Print the systemd unit without installing it")
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("Run the installer on the Orange Pi, in Linux.")
    uid = os.getuid()
    if uid == 0 and not args.print_only:
        parser.error("Run as your regular user. The installer calls sudo when needed.")

    python = Path(sys.executable).absolute()
    unit = service_unit(uid, python, PROJECT)
    if args.print_only:
        print(unit, end="")
        return
    if sys.version_info < (3, 12):
        parser.error("Run with .venv312/bin/python for Bluetooth support.")

    with TemporaryDirectory() as directory:
        path = Path(directory) / SERVICE_NAME
        path.write_text(unit, encoding="utf-8")
        subprocess.run(["sudo", "install", "-m", "644", str(path),
                        f"/etc/systemd/system/{SERVICE_NAME}"], check=True)
    subprocess.run(["sudo", "systemctl", "daemon-reload"], check=True)
    subprocess.run(["sudo", "systemctl", "enable", SERVICE_NAME], check=True)
    subprocess.run(["sudo", "systemctl", "restart", SERVICE_NAME], check=True)
    print(f"Installed {SERVICE_NAME}. Check: systemctl status {SERVICE_NAME}")


if __name__ == "__main__":
    main()
