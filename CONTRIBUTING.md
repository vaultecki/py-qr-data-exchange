# Contributing

Contributions are welcome. Please keep the code style consistent, make sure tests pass, and document any security-relevant changes.

## Setup

Set up the git hooks once after cloning (requires the `dev` extra):

```bash
pip install -e ".[dev]"
pre-commit install --hook-type pre-commit --hook-type pre-push
```

Ruff and mypy then run on every `git commit`; the full test suite runs on `git push`.

## Running tests

```bash
pytest
```

Each core module also has a `__main__` self-test for a quick manual check without pytest:

```bash
python -m app.crypt_utils
python -m app.qr_multi_part
python -m app.service
```

## Project structure

```
py-qr-data-exchange/
├── app/
│   ├── main.py              # GUI application (main window, tabs)
│   ├── cli.py               # command-line interface
│   ├── controller.py        # GUI controller (background threads)
│   ├── service.py           # QR generation/reading orchestration
│   ├── qr_multi_part.py     # packaging, per-part encryption, reassembly, tar extraction
│   ├── crypt_utils.py       # Argon2i + NaCl SecretBox
│   ├── print_pdf.py         # PDF for paper backups
│   └── extra_windows.py     # GUI tabs (GenerateTab, ReadTab) and the QR result window
├── tests/                   # pytest suite
├── docs/                    # documentation
├── packaging/               # Windows and Flatpak builds, license collection
├── run_app.py               # application entry point
└── README.md
```
