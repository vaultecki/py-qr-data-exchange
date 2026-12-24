# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

"""
Checks the finished Flatpak from the inside; run by smoke_test.sh.

Opens the real GUI once and sends a file through QR code images and back.
"""

import os
import tempfile
from importlib.metadata import distributions, version
from pathlib import Path

import app
from app import main, service

# Make sure to test the installed package and not a source folder.
assert app.__file__.startswith("/app/"), app.__file__
print("Version:", version("pyqrdataexchange"))

# Everything that is bundled must come with its license text.
components = [d for d in distributions() if str(d.locate_file("")).startswith("/app/")]
for dist in components:
    files = [f.name.lower() for f in dist.files or [] if ".dist-info" in str(f)]
    assert any("license" in f or "copying" in f for f in files), dist.metadata["Name"]
for name in ("tcl", "tk"):
    assert Path("/app/share/licenses", os.environ["FLATPAK_ID"], name, "license.terms").is_file()
print("Licenses: OK,", len(components), "Python packages")

gui = main.GuiClass()
gui.root.update()
print("GUI: OK, Tk", gui.root.tk.call("info", "patchlevel"))
gui.root.destroy()

with tempfile.TemporaryDirectory() as temp:
    source = Path(temp, "source.bin")
    source.write_bytes(os.urandom(3000))
    images, _ = service.generate_qr_from_paths([str(source)], "password", 2953)

    texts = []
    for number, image in enumerate(images):
        path = Path(temp, f"{number}.png")
        image.save(path)
        texts.append(service.read_qr_from_image(str(path)))

    [restored] = service.decrypt_qr_data(texts, "password", str(Path(temp, "out")))
    assert restored.read_bytes() == source.read_bytes()
print(f"Round trip: OK, {len(images)} QR codes")
