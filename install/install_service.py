"""Install the dashboard as a systemd service on the Orange Pi."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


SERVICE_NAME = "weather-display.service"
EINK_SERVICE_NAME = "weather-eink.service"
PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from weather_display.config import add_config_argument, config_path, parse_config


def unit_arg(value):
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return '"' + escaped.replace("\n", "\\n").replace("\r", "\\r") + '"'


def service_unit(uid, python, project, config):
    return f"""[Unit]
Description=Weather and reminders dashboard
Wants=network-online.target
After=network-online.target bluetooth.target

[Service]
Type=simple
User={uid}
ExecStart=:{unit_arg(python)} -u {unit_arg(project / "main.py")} --config {unit_arg(config)}
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
"""


def eink_service_unit(python, project, config):
    return f"""[Unit]
Description=Waveshare e-paper dashboard
Wants={SERVICE_NAME}
After={SERVICE_NAME}

[Service]
Type=simple
ExecStart=:{unit_arg(python)} -u {unit_arg(project / 'eink_display.py')} --config {unit_arg(config)}
Restart=on-failure
RestartSec=5
KillMode=mixed
KillSignal=SIGINT

[Install]
WantedBy=multi-user.target
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_config_argument(parser)
    parser.add_argument("--with-eink", action="store_true",
                        help="Also install the Waveshare display service")
    parser.add_argument("--print", action="store_true", dest="print_only",
                        help="Print the systemd unit without installing it")
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("Run the installer on the Orange Pi, in Linux.")
    uid = os.getuid()
    if uid == 0 and not args.print_only:
        parser.error("Run as your regular user. The installer calls sudo when needed.")

    config = args.config.absolute()
    settings = parse_config(parser, config)
    python = Path(sys.executable).absolute()
    units = {SERVICE_NAME: service_unit(uid, python, PROJECT, config)}
    if args.with_eink:
        units[EINK_SERVICE_NAME] = eink_service_unit(python, PROJECT, config)
    if args.print_only:
        print("\n".join(units.values()), end="")
        return
    if sys.version_info < (3, 12):
        parser.error("Run with .venv312/bin/python for Bluetooth support.")
    if args.with_eink:
        driver = settings["eink"]["driver"]
        if driver is None or not config_path(config, driver).is_file():
            parser.error("Set eink.driver to an existing Waveshare driver file in config.json.")

    with TemporaryDirectory() as directory:
        for name, unit in units.items():
            path = Path(directory) / name
            path.write_text(unit, encoding="utf-8")
            subprocess.run(["sudo", "install", "-m", "644", str(path),
                            f"/etc/systemd/system/{name}"], check=True)
    subprocess.run(["sudo", "systemctl", "daemon-reload"], check=True)
    subprocess.run(["sudo", "systemctl", "enable", *units], check=True)
    subprocess.run(["sudo", "systemctl", "restart", *units], check=True)
    print(f"Installed {', '.join(units)}. Check: systemctl status {' '.join(units)}")


if __name__ == "__main__":
    main()
