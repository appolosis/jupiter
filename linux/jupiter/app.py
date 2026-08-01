from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw  # noqa: E402

from .constants import APP_ID
from .window import JupiterWindow


class JupiterApplication(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)
        self._window: JupiterWindow | None = None

    def do_activate(self) -> None:
        if self._window is None:
            self._window = JupiterWindow(application=self)
        self._window.present()
