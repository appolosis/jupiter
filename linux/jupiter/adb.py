"""USB transport helper: shells out to the system `adb` binary.

We don't reimplement the ADB protocol -- `adb` already handles USB device
enumeration and authorization. All we need from it is:
  1. a list of attached device serials
  2. `adb reverse` to tunnel the phone's TCP server port to localhost
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass


class AdbError(RuntimeError):
    pass


@dataclass(frozen=True)
class Device:
    serial: str
    model: str = ""

    def __str__(self) -> str:
        return f"{self.model} ({self.serial})" if self.model else self.serial


def is_available() -> bool:
    return shutil.which("adb") is not None


def list_devices() -> list[Device]:
    """Return USB devices that are connected and authorized."""
    try:
        out = subprocess.run(
            ["adb", "devices", "-l"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout
    except (subprocess.SubprocessError, OSError) as e:
        raise AdbError(str(e)) from e

    devices: list[Device] = []
    for line in out.splitlines()[1:]:
        line = line.strip()
        if not line or "device" not in line.split():
            continue
        parts = line.split()
        serial = parts[0]
        model = ""
        for field in parts[1:]:
            if field.startswith("model:"):
                model = field.split(":", 1)[1]
        devices.append(Device(serial=serial, model=model))
    return devices


def reverse_tunnel(serial: str, port: int) -> None:
    """Forward <port> on the phone to the same port on localhost."""
    try:
        subprocess.run(
            ["adb", "-s", serial, "reverse", f"tcp:{port}", f"tcp:{port}"],
            capture_output=True, text=True, timeout=5, check=True,
        )
    except subprocess.CalledProcessError as e:
        raise AdbError(e.stderr.strip() or str(e)) from e
    except OSError as e:
        raise AdbError(str(e)) from e


def remove_reverse(serial: str, port: int) -> None:
    """Best-effort teardown; ignore failures (device may already be gone)."""
    try:
        subprocess.run(
            ["adb", "-s", serial, "reverse", "--remove", f"tcp:{port}"],
            capture_output=True, text=True, timeout=5,
        )
    except OSError:
        pass
