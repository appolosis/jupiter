from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib  # noqa: E402

from . import adb, pairing
from .constants import DEFAULT_PORT
from .receiver import Receiver, State


class CastVideoWindow(Gtk.Window):
    """Standalone window that hosts the video while casting.

    Kept separate from the main window (sidebar + controls) so it can be
    freely resized or maximized into landscape without fighting the
    sidebar for space.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_title("Jupiter — Casting")
        # 16:9 landscape default; the window is otherwise freely resizable.
        self.set_default_size(960, 540)

        self.picture = Gtk.Picture()
        self.picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        self.picture.set_hexpand(True)
        self.picture.set_vexpand(True)
        # Without an opaque background, the split second between the stream
        # ending and us hiding the window (or any frame where the paintable
        # is unset) paints nothing -- which shows through as a transparent
        # rectangle instead of a normal-looking window.
        self.picture.add_css_class("background")
        self.set_child(self.picture)

        # We never destroy this window (see hide() below) -- destroying it
        # would leave callers holding a dead GObject that renders as a blank/
        # transparent surface if presented again. Closing (titlebar X, or
        # the stream ending) just hides it; the same instance gets reused
        # for the next cast.
        self.connect("close-request", self._on_close_request)
        self._on_user_close: callable | None = None

    def _on_close_request(self, *_args) -> bool:
        if self._on_user_close is not None:
            self._on_user_close()
        self.hide()
        return True

    def set_on_user_close(self, callback) -> None:
        self._on_user_close = callback


class JupiterWindow(Adw.ApplicationWindow):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_title("Jupiter")
        self.set_default_size(360, 700)
        self.set_resizable(False)

        self._receiver = Receiver(self._on_receiver_state_changed)
        self._active = False
        self._active_device: adb.Device | None = None
        self._video_window: CastVideoWindow | None = None

        toolbar_view = Adw.ToolbarView()
        toolbar_view.add_top_bar(Adw.HeaderBar())
        self.set_content(toolbar_view)

        self._toast_overlay = Adw.ToastOverlay()
        toolbar_view.set_content(self._toast_overlay)
        self._toast_overlay.set_child(self._build_sidebar())

        self._refresh_devices()
        self._update_qr()

    # ---- sidebar ---------------------------------------------------

    def _build_sidebar(self) -> Gtk.Widget:
        sidebar = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            margin_top=18, margin_bottom=18, margin_start=18, margin_end=18,
        )
        sidebar.set_size_request(300, -1)
        sidebar.add_css_class("background")

        # Connection mode
        mode_group = Adw.PreferencesGroup(title="Connection")
        self._mode_row = Adw.ComboRow(title="Type")
        self._mode_row.set_model(Gtk.StringList.new(["USB", "Wi-Fi"]))
        self._mode_row.connect("notify::selected", lambda *_: self._on_mode_changed())
        mode_group.add(self._mode_row)
        sidebar.append(mode_group)

        # USB panel
        self._usb_group = Adw.PreferencesGroup(title="USB device")
        self._device_row = Adw.ComboRow(title="Device")
        self._device_row.set_model(Gtk.StringList.new(["No devices found"]))
        self._usb_group.add(self._device_row)

        refresh_btn = Gtk.Button(label="Refresh devices")
        refresh_btn.connect("clicked", lambda *_: self._refresh_devices())
        refresh_row = Adw.ActionRow()
        refresh_row.set_child(refresh_btn)
        self._usb_group.add(refresh_row)
        sidebar.append(self._usb_group)

        # Wi-Fi panel: QR code pairing. The phone scans this to learn our
        # address instead of anyone typing an IP in by hand.
        self._wifi_group = Adw.PreferencesGroup(
            title="Wi-Fi",
            description="Scan this from the Jupiter app on your phone",
        )
        self._qr_picture = Gtk.Picture()
        self._qr_picture.set_size_request(220, 220)
        self._qr_picture.set_can_shrink(False)
        self._qr_picture.set_margin_top(6)
        self._qr_picture.set_margin_bottom(6)
        self._wifi_group.add(self._qr_picture)

        self._qr_fallback_label = Gtk.Label(wrap=True, selectable=True)
        self._qr_fallback_label.add_css_class("dim-label")
        self._qr_fallback_label.add_css_class("caption")
        self._wifi_group.add(self._qr_fallback_label)

        sidebar.append(self._wifi_group)
        self._wifi_group.set_visible(False)

        # Port (shared)
        port_group = Adw.PreferencesGroup()
        self._port_row = Adw.SpinRow.new_with_range(1024, 65535, 1)
        self._port_row.set_title("Port")
        self._port_row.set_value(DEFAULT_PORT)
        self._port_row.connect("notify::value", lambda *_: self._update_qr())
        port_group.add(self._port_row)
        sidebar.append(port_group)

        # Start/stop button
        self._start_btn = Gtk.Button(label="Start")
        self._start_btn.add_css_class("suggested-action")
        self._start_btn.add_css_class("pill")
        self._start_btn.connect("clicked", lambda *_: self._on_start_clicked())
        sidebar.append(self._start_btn)

        # Status
        self._status_label = Gtk.Label(label="Idle", wrap=True)
        self._status_label.add_css_class("dim-label")
        sidebar.append(self._status_label)

        note = Gtk.Label(
            label="Video opens in its own window, so you can resize it into landscape.",
            wrap=True,
        )
        note.add_css_class("dim-label")
        note.add_css_class("caption")
        sidebar.append(note)

        return sidebar

    # ---- behavior ----------------------------------------------------

    def _on_mode_changed(self) -> None:
        usb_selected = self._mode_row.get_selected() == 0
        self._usb_group.set_visible(usb_selected)
        self._wifi_group.set_visible(not usb_selected)
        if not usb_selected:
            self._update_qr()

    def _update_qr(self) -> None:
        ip = pairing.get_lan_ip()
        port = int(self._port_row.get_value())
        if ip is None:
            self._qr_picture.set_visible(False)
            self._qr_fallback_label.set_label("No network connection found.")
            return
        uri = pairing.build_pairing_uri(ip, port)
        self._qr_picture.set_paintable(pairing.generate_qr_texture(uri))
        self._qr_picture.set_visible(True)
        self._qr_fallback_label.set_label(f"Or enter manually: {ip}:{port}")

    def _refresh_devices(self) -> None:
        if not adb.is_available():
            self._device_row.set_model(Gtk.StringList.new(["adb not found"]))
            return
        try:
            devices = adb.list_devices()
        except adb.AdbError as e:
            self._device_row.set_model(Gtk.StringList.new([f"adb error: {e}"]))
            return
        self._devices = devices
        labels = [str(d) for d in devices] or ["No devices found"]
        self._device_row.set_model(Gtk.StringList.new(labels))

    def _on_start_clicked(self) -> None:
        if self._active:
            self._stop()
            return

        port = int(self._port_row.get_value())
        usb_selected = self._mode_row.get_selected() == 0

        if usb_selected:
            if not getattr(self, "_devices", None):
                self._toast("No USB device selected")
                return
            device = self._devices[self._device_row.get_selected()]
            try:
                adb.reverse_tunnel(device.serial, port)
            except adb.AdbError as e:
                self._toast(f"adb reverse failed: {e}")
                return
            self._active_device = device
        else:
            self._active_device = None

        self._active = True
        self._start_btn.set_label("Stop")
        self._start_btn.remove_css_class("suggested-action")
        self._start_btn.add_css_class("destructive-action")

        if self._receiver.embedded:
            self._open_video_window()

        self._receiver.start_listening(port)

    def _open_video_window(self) -> None:
        if self._video_window is None:
            self._video_window = CastVideoWindow(application=self.get_application())
            self._video_window.set_on_user_close(self._stop)
        self._video_window.present()

    def _close_video_window(self) -> None:
        if self._video_window is not None:
            self._video_window.hide()

    def _stop(self) -> None:
        self._receiver.disconnect()
        self._close_video_window()
        if self._active_device is not None:
            adb.remove_reverse(self._active_device.serial, int(self._port_row.get_value()))
            self._active_device = None
        self._active = False
        self._start_btn.set_label("Start")
        self._start_btn.remove_css_class("destructive-action")
        self._start_btn.add_css_class("suggested-action")

    def _on_receiver_state_changed(self, state: State, message: str) -> None:
        def update():
            self._status_label.set_label(message)
            if state == State.PLAYING and self._video_window is not None:
                self._video_window.picture.set_paintable(self._receiver.get_paintable())
            if state == State.ERROR:
                self._toast(message)
                self._active = False
                self._close_video_window()
                self._start_btn.set_label("Start")
                self._start_btn.remove_css_class("destructive-action")
                self._start_btn.add_css_class("suggested-action")
            return False

        GLib.idle_add(update)

    def _toast(self, message: str) -> None:
        self._toast_overlay.add_toast(Adw.Toast(title=message, timeout=4))
