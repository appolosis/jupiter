"""Wi-Fi pairing: encode this machine's address as a QR code the phone scans.

Since the receiver is the TCP server (see receiver.py), the phone needs to
learn this machine's LAN IP somehow. Typing it in by hand works, but a QR
code -- the same idea RedMagic's own Smart Cast pairing uses -- means the
user never has to.
"""

from __future__ import annotations

import io
import socket
import subprocess

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib  # noqa: E402

import qrcode

URI_SCHEME = "jupiter"


# Interfaces we never want to hand out as the pairing address: a VPN/overlay
# IP (Tailscale, WireGuard, ...) may not even be reachable from the phone's
# actual Wi-Fi network, and would silently break QR pairing if it happened
# to be the default route.
_VIRTUAL_IFACE_PREFIXES = ("lo", "tailscale", "wg", "tun", "docker", "veth", "br-", "virbr", "ppp", "zt")


def get_lan_ip() -> str | None:
    """Best-effort discovery of this machine's real LAN-facing IP.

    Prefers a physical/Wi-Fi interface (via `ip addr`) over whatever the
    default route happens to be, since VPNs like Tailscale routinely hijack
    the default route without being reachable from a plain local network.
    """
    try:
        out = subprocess.run(
            ["ip", "-4", "-o", "addr", "show", "scope", "global"],
            capture_output=True, text=True, timeout=3, check=True,
        ).stdout
        for line in out.splitlines():
            parts = line.split()
            iface, addr = parts[1], parts[3].split("/")[0]
            if not iface.startswith(_VIRTUAL_IFACE_PREFIXES):
                return addr
    except (subprocess.SubprocessError, OSError, IndexError):
        pass

    # Fallback for systems without `ip`, or if nothing matched above: the
    # UDP-connect trick (may pick a VPN interface, but better than nothing).
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        except OSError:
            return None


def build_pairing_uri(ip: str, port: int) -> str:
    return f"{URI_SCHEME}://{ip}:{port}"


def generate_qr_texture(data: str, box_size: int = 8, border: int = 2) -> Gdk.Texture:
    """Render `data` as a QR code and return it as a Gdk.Texture, ready to
    hand to Gtk.Picture.set_paintable()."""
    img = qrcode.make(data, box_size=box_size, border=border)
    buf = io.BytesIO()
    img.save(buf, format="PNG")

    stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(buf.getvalue()))
    pixbuf = GdkPixbuf.Pixbuf.new_from_stream(stream, None)
    return Gdk.Texture.new_for_pixbuf(pixbuf)
