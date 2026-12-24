# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

import tkinter
from tkinter import font

import pytest
from helpers import pump_until

from app import extra_windows
from app import main as main_module
from app.main import GuiClass


@pytest.fixture
def gui():
    try:
        instance = GuiClass()
    except tkinter.TclError as e:
        pytest.skip(f"no display available for Tk: {e}")
    instance.root.withdraw()
    yield instance
    instance.root.destroy()


@pytest.fixture(autouse=True)
def stub_messageboxes(monkeypatch):
    # Real modal dialogs would block waiting for a human to click OK.
    monkeypatch.setattr(extra_windows.messagebox, "showinfo", lambda *a, **k: None)
    monkeypatch.setattr(extra_windows.messagebox, "showerror", lambda *a, **k: None)
    monkeypatch.setattr(extra_windows.messagebox, "showwarning", lambda *a, **k: None)


def enter_password(gui, password, repeated=None):
    gui.generate_tab.password_var.set(password)
    gui.generate_tab.password_repeat_var.set(password if repeated is None else repeated)


def test_read_qr_button_was_removed():
    # Regression guard: the single-image "Read QR" button/handler was intentionally
    # removed once ReadWindow (now ReadTab) could add QR images itself.
    assert not hasattr(GuiClass, "click_button_read_qr")


def test_gui_has_generate_and_read_tabs(gui):
    assert isinstance(gui.generate_tab, extra_windows.GenerateTab)
    assert isinstance(gui.read_tab, extra_windows.ReadTab)
    assert gui.generate_tab.winfo_toplevel() is gui.root
    assert gui.read_tab.winfo_toplevel() is gui.root


@pytest.mark.parametrize("font_scale", [1, 2])
def test_window_is_large_enough_for_its_content(gui, font_scale):
    # On displays with 200 % scaling the fixed window size used to cut off buttons.
    for name in ("TkDefaultFont", "TkTextFont"):
        named_font = font.nametofont(name, root=gui.root)
        named_font.configure(size=named_font.actual("size") * font_scale)
    gui._fit_window()
    gui.root.deiconify()
    gui.root.update()

    needed = (gui.root.winfo_reqwidth(), gui.root.winfo_reqheight())
    screen = (gui.root.winfo_screenwidth(), gui.root.winfo_screenheight())
    size = tuple(int(n) for n in gui.root.geometry().split("+")[0].split("x"))
    for i in (0, 1):
        assert size[i] >= min(needed[i], screen[i])
        assert gui.root.minsize()[i] >= min(needed[i], screen[i])


def test_validate_inputs_requires_password(gui):
    assert gui.generate_tab._validate_inputs() is False


def test_validate_inputs_requires_selected_paths_for_generate(gui):
    enter_password(gui, "pw123")
    assert gui.generate_tab._validate_inputs() is False

    gui.generate_tab.selected_paths = ["/some/file.txt"]
    assert gui.generate_tab._validate_inputs() is True


@pytest.mark.parametrize("repeated", ["", "pw124", "pw123 "])
def test_generate_requires_matching_passwords(gui, monkeypatch, repeated):
    errors, started = [], []
    monkeypatch.setattr(extra_windows.messagebox, "showerror", lambda *a: errors.append(a))
    monkeypatch.setattr(
        gui.generate_tab.controller, "generate_qr_async", lambda *a, **k: started.append(a)
    )
    gui.generate_tab.selected_paths = ["/some/file.txt"]
    enter_password(gui, "pw123", repeated)

    gui.generate_tab.click_button_generate()

    assert errors == [("Error", "The passwords do not match.")]
    assert started == []


def test_browse_files_updates_selection_and_display(gui, monkeypatch, tmp_path):
    file_a = tmp_path / "a.txt"
    file_b = tmp_path / "b.txt"
    file_a.write_text("a")
    file_b.write_text("b")
    monkeypatch.setattr(
        extra_windows.filedialog, "askopenfilenames", lambda **kwargs: (str(file_a), str(file_b))
    )

    gui.generate_tab.click_button_browse_files()

    assert gui.generate_tab.selected_paths == [str(file_a), str(file_b)]
    assert gui.generate_tab.entry_filename.get() == "2 items selected"


def test_browse_single_file_shows_full_path(gui, monkeypatch, tmp_path):
    file_a = tmp_path / "a.txt"
    file_a.write_text("a")
    monkeypatch.setattr(
        extra_windows.filedialog, "askopenfilenames", lambda **kwargs: (str(file_a),)
    )

    gui.generate_tab.click_button_browse_files()

    assert gui.generate_tab.selected_paths == [str(file_a)]
    assert gui.generate_tab.entry_filename.get() == str(file_a)


def test_browse_folder_updates_selection_and_display(gui, monkeypatch, tmp_path):
    monkeypatch.setattr(extra_windows.filedialog, "askdirectory", lambda **kwargs: str(tmp_path))

    gui.generate_tab.click_button_browse_folder()

    assert gui.generate_tab.selected_paths == [str(tmp_path)]
    assert gui.generate_tab.entry_filename.get() == str(tmp_path)


def test_click_button_generate_opens_qr_window_on_success(gui, monkeypatch, tmp_path, password):
    f = tmp_path / "file.txt"
    f.write_text("gui generate test")
    enter_password(gui, password)
    gui.generate_tab.selected_paths = [str(f)]

    opened = {}
    monkeypatch.setattr(
        main_module.extra_windows, "QrWindow",
        lambda master, images, texts: opened.update(master=master, images=images, texts=texts)
    )

    gui.generate_tab.click_button_generate()

    assert pump_until(gui.root, lambda: bool(opened))
    assert opened["master"] is gui.root
    assert len(opened["images"]) == len(opened["texts"]) == 1
    state = str(gui.generate_tab.button_generate.cget("state"))
    assert state == "normal"  # re-enabled after success


def test_click_button_generate_shows_error_on_failure(gui, monkeypatch, tmp_path, password):
    enter_password(gui, password)
    gui.generate_tab.selected_paths = [str(tmp_path / "does-not-exist.txt")]

    shown = {}
    monkeypatch.setattr(
        extra_windows.messagebox, "showerror",
        lambda title, msg: shown.update(title=title, msg=msg)
    )

    gui.generate_tab.click_button_generate()

    assert pump_until(gui.root, lambda: bool(shown))
    state = str(gui.generate_tab.button_generate.cget("state"))
    assert state == "normal"  # re-enabled after error too


@pytest.mark.parametrize("confirmed", [True, False])
def test_generating_many_parts_asks_first(gui, monkeypatch, tmp_path, password, confirmed):
    f = tmp_path / "file.txt"
    f.write_text("x")
    enter_password(gui, password)
    gui.generate_tab.selected_paths = [str(f)]

    questions, opened, errors = [], [], []
    monkeypatch.setattr(extra_windows.qr_multi_part, "MANY_PARTS", 1)
    monkeypatch.setattr(
        extra_windows.messagebox, "askyesno", lambda *a: questions.append(a) or confirmed
    )
    monkeypatch.setattr(extra_windows.messagebox, "showerror", lambda *a: errors.append(a))
    monkeypatch.setattr(extra_windows, "QrWindow", lambda *a: opened.append(a))

    gui.generate_tab.click_button_generate()

    button = gui.generate_tab.button_generate
    assert pump_until(gui.root, lambda: str(button.cget("state")) == "normal")
    assert len(questions) == 1
    assert len(opened) == (1 if confirmed else 0)
    assert errors == []
