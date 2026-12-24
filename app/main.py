# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

import logging
import tkinter
from tkinter import ttk

from app import extra_windows

logger = logging.getLogger(__name__)
MAX_QR_CODE_BYTES = 2953

# Window sizes in pixels; larger if the content needs more space
MIN_SIZE = (640, 320)
DEFAULT_SIZE = (680, 380)

try:
    from tkinterdnd2 import TkinterDnD
    DND_AVAILABLE = True
except ImportError:
    DND_AVAILABLE = False


class GuiClass:
    def __init__(self):
        logger.debug("init gui")
        self.root = TkinterDnD.Tk() if DND_AVAILABLE else tkinter.Tk()
        self.root.title("PyQrDataExchange")
        self.root.withdraw()  # shown once its size is known

        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        # Some Tk builds/themes leave TEntry's fieldbackground unset, which makes
        # entry fields visually blend into the surrounding frame. Set it explicitly.
        style.configure("TEntry", fieldbackground="white", foreground="black")
        style.map(
            "TEntry",
            fieldbackground=[("readonly", "#e8e8e8"), ("disabled", "#e8e8e8")],
            foreground=[("disabled", "#888888")],
        )

        notebook = ttk.Notebook(self.root)
        notebook.pack(fill=tkinter.BOTH, expand=True)

        self.generate_tab = extra_windows.GenerateTab(notebook, MAX_QR_CODE_BYTES)
        self.read_tab = extra_windows.ReadTab(notebook)

        notebook.add(self.generate_tab, text="Generate QR")
        notebook.add(self.read_tab, text="Read QR")

        self._fit_window()
        self.root.deiconify()

    def _fit_window(self):
        """
        Makes the window large enough for its content.

        Fonts grow with the display scaling, so a fixed size in pixels would cut
        off buttons on high-resolution displays.
        """
        self.root.update_idletasks()
        needed_width = min(self.root.winfo_reqwidth(), self.root.winfo_screenwidth())
        needed_height = min(self.root.winfo_reqheight(), self.root.winfo_screenheight())
        self.root.minsize(max(MIN_SIZE[0], needed_width), max(MIN_SIZE[1], needed_height))
        width = max(DEFAULT_SIZE[0], needed_width)
        height = max(DEFAULT_SIZE[1], needed_height)
        self.root.geometry(f"{width}x{height}")

    def run(self):
        self.root.mainloop()


def run_app():
    logging.info("start py-qr-data-exchange")
    GuiClass().run()


if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG)
    run_app()
