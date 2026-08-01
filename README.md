# Jupiter

A from-scratch, low-latency phone-to-CachyOS screen casting app, in the spirit
of RedMagic's Smart Cast. No scrcpy dependency — the capture, encoding, and
receiving pipeline are all custom.

```
CachyOS desktop (server)                    Android phone (client)
┌──────────────────────┐   H.264 (Annex-B)  ┌───────────────────┐
│ tcpserversrc          │   raw TCP stream   │ MediaProjection    │
│ -> h264parse          │ <─────────────────  │ -> MediaCodec H264 │
│ -> vah264dec / avdec  │  USB (adb reverse) │ -> TCP client       │
│ -> GTK4 window / QR   │  or Wi-Fi (LAN)    │                     │
└──────────────────────┘                    └───────────────────┘
     linux/                                        android/
```

The Linux app is the TCP **server** and the phone is the **client** that
connects out to it. That's what makes QR-code pairing possible: the
CachyOS box is the side with a screen, so it's the side that should be
"discoverable" (shows an address to scan), while the phone — which has the
camera — connects out to whatever it scans.

The wire format is intentionally dumb: the phone writes a raw H.264 Annex-B
elementary stream (start-code-prefixed NAL units, exactly what
`MediaCodec` already outputs) directly to the socket. No container, no
custom framing. `h264parse` on the receiving end finds NAL boundaries on
its own. This keeps both sides simple and is the same trick tools like
scrcpy rely on.

## Layout

- `android/` — Kotlin/Gradle sender app. Screen-captures via
  `MediaProjection`, encodes with `MediaCodec` (hardware H.264, tuned for
  low latency), and streams it out over a TCP client connection. Can fill
  in the receiver's address by scanning its QR code.
- `linux/` — Python + GTK4/libadwaita receiver app. TCP server; accepts a
  connection over USB (via `adb reverse`) or Wi-Fi (QR pairing or manual
  IP), decodes with GStreamer (hardware-accelerated via `vah264dec` when
  available), and displays the video.

## Status / what's implemented

**v1 (this session): screen mirroring + QR pairing.** No audio, no
touch/mouse input passthrough yet — see "Not yet built" below.

## Running the Linux receiver

Dependencies (already present on this CachyOS install): `python-gobject`,
`gtk4`, `libadwaita`, `gstreamer` + `gst-plugins-base/good/bad` (for
`va`/hardware decode), `android-tools` (`adb`), `zbar` (only used to
smoke-test QR decoding, not a runtime dependency).

`qrcode` (for generating the pairing QR code) isn't packaged for the
system Python here and PEP 668 blocks a plain `pip install` into it, so
this project uses a venv layered on top of the system site-packages (so it
still sees the system GTK4/libadwaita bindings):

```sh
cd linux
python3 -m venv --system-site-packages .venv
.venv/bin/pip install qrcode
```

Optional, for video embedded directly in the app window instead of a
separate player window:

```sh
sudo pacman -S gst-plugin-gtk4
```

Run it:

```sh
.venv/bin/python -m jupiter
```

## Building the Android sender

This machine doesn't have a JDK or Android SDK installed, so the app
couldn't be compiled/tested here — but the project is a complete, standard
Gradle project. Easiest path:

1. Open the `android/` folder in Android Studio. It will offer to
   provision the Gradle wrapper and SDK automatically.
2. Build & install the `app` module onto your phone (USB debugging must be
   enabled: Settings → About phone → tap Build number 7×, then
   Settings → Developer options → USB debugging).

To build headlessly from CachyOS instead, install a JDK and the Android
command-line tools (`jdk-openjdk`, `android-sdk-cmdline-tools-latest` from
the AUR, or similar), generate the Gradle wrapper (`gradle wrapper`) inside
`android/`, then `./gradlew installDebug`.

## Pairing & casting

**USB (recommended — lowest latency, closest to what scrcpy uses):**

1. Plug the phone in, enable USB debugging, accept the RSA prompt on the
   phone.
2. In the Linux app, choose "USB", hit "Refresh devices", pick your phone,
   hit "Start" — this runs `adb reverse` to tunnel the port over USB and
   starts the receiver listening.
3. On the phone, open Jupiter — Host defaults to `127.0.0.1` (reachable
   via the `adb reverse` tunnel), leave it as-is. Tap "Start Casting",
   accept the screen capture prompt.
4. Video should appear within a second or two.

**Wi-Fi (QR pairing):**

1. Make sure the phone and the CachyOS machine are on the same network.
2. In the Linux app, choose "Wi-Fi", hit "Start" — it shows a QR code
   encoding its own address (`jupiter://<ip>:<port>`).
3. On the phone, open Jupiter, tap "Scan QR to Connect", point the
   camera at the code. Host/port fill in automatically (or type them in
   manually using the address printed under the QR code).
4. Tap "Start Casting", accept the screen capture prompt.

## Not yet built (explicit follow-ups, not started)

- **Audio.** Would use Android's `AudioPlaybackCapture` API (29+),
  encoded separately (e.g. Opus) and muxed over a second socket or a
  length-prefixed multiplexed channel — the current raw-elementary-stream
  wire format has no room for a second stream without adding framing.
- **Input passthrough** (control the phone from the PC with mouse/keyboard).
  Would inject via `adb shell input tap/swipe` (works today, no root, but
  higher latency) or a native `uinput`-based approach for lower latency.
- **Wi-Fi auto-discovery (mDNS/NSD)** as an alternative to QR scanning for
  cases where using the camera is inconvenient.
- **AUR/CachyOS packaging** (`PKGBUILD`) for the receiver app, and a
  release build + signed APK for the sender.
- **Bitrate/resolution controls in the Linux UI.** There's currently no
  control channel back to the phone, so these are only adjustable by
  editing `H264Encoder`'s defaults on the Android side. A control channel
  would need to be added to the wire protocol.
- **QR pairing token/auth.** The QR code currently just encodes an
  IP:port on the trusted local network, same trust model as the rest of
  the app; anyone who can reach that port can connect. Fine for a home
  network, worth hardening before wider use.

## Notes from building this

- `gst-plugin-gtk4` (for embedded video, `gtk4paintablesink`) isn't
  installed by default on this machine; the receiver detects this at
  runtime and falls back to a separate `autovideosink` window
  automatically, no crash either way.
- Hardware H.264 decode via GStreamer's `va` plugin (`vah264dec`) is
  already available here (AMD Navi 32 + Granite Ridge iGPU) and is
  preferred automatically over software decode (`avdec_h264`).
- LAN IP autodetection specifically avoids picking a VPN/overlay interface
  (Tailscale, WireGuard, etc.) for the QR code — on this machine Tailscale
  overrides the default route, so the naive "connect a UDP socket and see
  which interface the kernel picks" trick returned the Tailscale IP
  instead of the real Wi-Fi IP. `pairing.get_lan_ip()` reads `ip addr`
  directly and skips known virtual interface prefixes first.
- Found and fixed a real bug while validating the pipeline end-to-end
  against a synthetic H.264 TCP stream: the low-latency `queue` element
  was originally placed *before* `h264parse`, operating on raw,
  undelimited TCP byte chunks. Leaking (dropping) one under backpressure —
  e.g. while `vah264dec` is still warming up — corrupts NAL unit
  boundaries and can make the parser lose sync for the rest of the
  connection. Moving the queue to *after* `h264parse` fixed it: what flows
  through there is whole access units, so leaking under backpressure just
  skips a frame, which is exactly the desired live low-latency behavior.
  Confirmed with 5 back-to-back synthetic-stream connection attempts, 0
  failures after the fix (previously intermittent, roughly 1 in 3).
