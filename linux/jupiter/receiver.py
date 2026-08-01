"""GStreamer pipeline that turns a raw H.264 TCP stream into on-screen video.

The receiver is the TCP *server* -- it binds a port and waits for the phone
to connect to it. This is what makes QR-code pairing possible: the Linux
box is the side with a screen, so it's the side that should be
"discoverable" (show an address), while the phone (which has the camera)
connects out to whatever it scans.

Wire format is intentionally dumb: the sender just writes an H.264 Annex-B
elementary stream to the socket (no container, no custom framing).
`h264parse` finds NAL start codes on its own, so nothing fancier is needed
for video-only casting.

Latency knobs:
  - `queue` is capped at 1 buffer and set to leak on overflow, so the
    pipeline never lets frames pile up waiting to be decoded/displayed.
  - Hardware decode (`vah264dec`) is preferred when available; falls back
    to software (`avdec_h264`) otherwise.
  - `sync=false` on the video sink disables clock-based pacing -- we want
    frames on screen the instant they're decoded, not held to a framerate.
"""

from __future__ import annotations

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst, GLib  # noqa: E402

from enum import Enum, auto
from typing import Callable, Optional


class State(Enum):
    IDLE = auto()
    LISTENING = auto()
    PLAYING = auto()
    ERROR = auto()


def _has_element(name: str) -> bool:
    return Gst.ElementFactory.find(name) is not None


class Receiver:
    """Owns one GStreamer pipeline for one cast session."""

    def __init__(self, on_state_changed: Callable[[State, str], None]):
        Gst.init(None)
        self._pipeline: Optional[Gst.Pipeline] = None
        self._on_state_changed = on_state_changed
        self.embedded = _has_element("gtk4paintablesink")
        self._decoder = "vah264dec" if _has_element("vah264dec") else "avdec_h264"

    def get_paintable(self):
        """Only meaningful when self.embedded is True (before or after connect())."""
        if not self._pipeline:
            return None
        sink = self._pipeline.get_by_name("sink")
        return sink.get_property("paintable") if sink else None

    def start_listening(self, port: int) -> None:
        self.disconnect()

        sink_desc = "gtk4paintablesink name=sink" if self.embedded else "autovideosink name=sink sync=false"
        pipeline_desc = (
            f"tcpserversrc host=0.0.0.0 port={port} ! "
            # The queue must sit AFTER h264parse. Before it, it would be
            # leaking raw undelimited TCP byte chunks -- dropping one
            # corrupts NAL unit boundaries and can make the parser lose
            # sync entirely under backpressure (e.g. while a hardware
            # decoder is still warming up). After parsing, what flows
            # through is whole access units, so leaking under backpressure
            # just skips a frame -- exactly the live low-latency behavior
            # we want.
            f"h264parse ! "
            f"queue max-size-buffers=1 max-size-bytes=0 max-size-time=0 leaky=downstream ! "
            f"{self._decoder} ! videoconvert ! {sink_desc}"
        )
        try:
            self._pipeline = Gst.parse_launch(pipeline_desc)
        except GLib.Error as e:
            self._on_state_changed(State.ERROR, f"Failed to build pipeline: {e}")
            return

        bus = self._pipeline.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self._on_bus_message)

        self._on_state_changed(State.LISTENING, f"Waiting for phone to connect on port {port}…")
        self._pipeline.set_state(Gst.State.PLAYING)

    def disconnect(self) -> None:
        if self._pipeline is not None:
            self._pipeline.set_state(Gst.State.NULL)
            self._pipeline = None
        self._on_state_changed(State.IDLE, "Disconnected")

    def _on_bus_message(self, _bus: Gst.Bus, message: Gst.Message) -> None:
        t = message.type
        if t == Gst.MessageType.ERROR:
            err, debug = message.parse_error()
            self._on_state_changed(State.ERROR, err.message)
            self.disconnect()
        elif t == Gst.MessageType.EOS:
            self._on_state_changed(State.ERROR, "Stream ended")
            self.disconnect()
        elif t == Gst.MessageType.STATE_CHANGED and message.src == self._pipeline:
            _old, new, _pending = message.parse_state_changed()
            if new == Gst.State.PLAYING:
                self._on_state_changed(State.PLAYING, "Casting")
