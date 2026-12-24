<p align="center">
  <img src="packaging/icon/icon.svg" width="160" alt="PyQrDataExchange logo: a QR code with a padlock in one corner">
</p>

# PyQrDataExchange

[![Tests](https://github.com/vaultecki/py-qr-data-exchange/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/vaultecki/py-qr-data-exchange/actions/workflows/test.yml)
[![Latest release](https://img.shields.io/github/v/release/vaultecki/py-qr-data-exchange)](https://github.com/vaultecki/py-qr-data-exchange/releases/latest)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

**Turn files into encrypted QR codes and back again. No network, no cloud, no account.**

Useful for:

- moving small files to or from an offline computer
- printing encrypted backups of keys, configs or notes
- sharing small files as password-protected images

Best for files up to a few dozen KB: each QR code holds about 2 KB of compressed data.
QR codes are read from image files; there is no built-in camera scanner.

**[Download for Windows or Linux](https://github.com/vaultecki/py-qr-data-exchange/releases/latest)**

## What it looks like

**1. Choose files or a folder and a password**

<img src="docs/images/generate.png" width="560" alt="Generate QR tab with a password and a selected folder">

**2. Save the QR codes, then print or transfer them**

<img src="docs/images/qr-codes.png" width="420" alt="Result window showing the first of three QR codes">

**3. Load the images on the other side and restore the files**

<img src="docs/images/read.png" width="560" alt="Read QR tab with 3 of 3 parts loaded">

## Installation

### Windows and Linux downloads

The [latest release](https://github.com/vaultecki/py-qr-data-exchange/releases/latest) contains the
graphical app, no Python needed:

- **Windows:** download the `.exe` and start it.
- **Linux:** download the `.flatpak` and install it:

  ```bash
  flatpak install --user PyQRDataExchange.flatpak
  ```

### With Python

Python 3.12 or higher. This installs the graphical app and the command line tool:

```bash
git clone https://github.com/vaultecki/py-qr-data-exchange
cd py-qr-data-exchange
pip install .
```

### Optional extras

| Command | Adds |
|---|---|
| `pip install ".[dnd]"` | Drag & drop in the graphical app |
| `pip install ".[qreader]"` | [`qreader`](https://pypi.org/project/qreader/) as an additional QR code reader. Much larger, and partly [under the AGPL-3.0](#third-party-software) |

## Quick start

Graphical app:

```bash
pyqrdataexchange-gui
```

Command line, asks for the password:

```bash
pyqrdataexchange generate -i secret.txt -o qrcode.png
pyqrdataexchange read -i qrcode.png -o restored/
```

Larger content is split into several QR codes. Pass all of them when reading, in any order:

```bash
pyqrdataexchange generate -i notes.txt photo.jpg documents/ -o backup.png
pyqrdataexchange read -i backup_part*.png -o restored/
```

For a paper backup, create a PDF with one sturdier QR code per page:

```bash
pyqrdataexchange generate -i keys.txt --print -o backup.pdf
```

More in the [usage guide](docs/usage.md).

## Good to know

- **There is no password recovery.** Without the password, the data is lost.
- **Test printed codes** by reading them back before you rely on them. Use the print mode, as normal codes are very dense; see [Printing](docs/usage.md#printing).
- **Size adds up quickly.** 10 KB of already compressed content need 5 QR codes, 1 MB more than 450. See [Size limits](docs/usage.md#size-limits).

## Security

- Encrypted with NaCl SecretBox (XSalsa20-Poly1305); the key is derived from your password with Argon2i.
- File names and contents inside the QR codes are only visible with the password. Changed codes are detected.
- Not hidden: that the data is encrypted, and roughly how large it is.
- Decrypted content is checked before anything is written. Links and paths outside the output folder are refused.

Use a long passphrase and keep it separate from the QR codes. **This project has not been
independently audited.** Details are in [How it works](docs/how-it-works.md).

## FAQ

**Do I need an internet connection?** No; everything runs locally.

**Can I read QR codes from older versions?** Yes, from v0.3.1 on. The exception are codes that contain symbolic or hard links, which are refused for security reasons.

**Can I change the password later?** No. Restore the files with the old password, then generate new QR codes.

## Documentation

- [Usage guide](docs/usage.md): graphical app, command line, size limits, printing
- [How it works](docs/how-it-works.md): data format, design decisions, encryption
- [Troubleshooting](docs/troubleshooting.md): error messages and what to do
- [Contributing](CONTRIBUTING.md): setup, tests, project structure

## License

Copyright 2025 ecki
SPDX-License-Identifier: Apache-2.0

### Third-party software

The downloads contain other software under its own licenses, mostly MIT, BSD, Apache-2.0 and similar ones:

- **Windows:** all license texts are in `PyQRDataExchange-<version>-windows-licenses.txt` next to the `.exe` on the release page.
- **Flatpak:** the license texts are inside the package, next to each Python package (`/app/lib/python3.*/site-packages/*.dist-info/`) and in `/app/share/licenses/`.

The Flatpak contains [FFmpeg](https://ffmpeg.org) as part of [opencv-python](https://github.com/opencv/opencv-python), as separate shared libraries under the LGPL 2.1 or later. The sources and build scripts are available from these projects.

The optional `qreader` extra is not part of the downloads. It installs [ultralytics](https://github.com/ultralytics/ultralytics), which is licensed under the **AGPL-3.0**. Keep this in mind if you want to redistribute a version that includes it.
