# Usage

[Back to the README](../README.md)

- [GUI](#gui)
- [Command line](#command-line)
- [Size limits](#size-limits)
- [Printing](#printing)

## GUI

The main window has two tabs, "Generate QR" and "Read QR" -- each keeps
its own password field.
Generating still opens a separate window for the resulting QR code(s), so it can be browsed and
saved without losing your place in the main window.

### Encrypting files/folders to QR codes

1. Start the app: `pyqrdataexchange-gui`, "Generate QR" tab.
2. Enter a password twice (required; no length limit).
3. Select input:
   - "Browse Files": one or more files (multi-select supported)
   - "Browse Folder": a whole directory, added recursively
   - or drag & drop files/folders directly onto the field (requires `tkinterdnd2`, see
     [Installation](../README.md#optional-extras))
4. Click "Generate QR". Each QR code involves its own key derivation, so payloads needing many QR codes take correspondingly longer than a single one.
5. A navigation window opens (used the same way for one part or many):
   - "◄ Previous" / "Next ►" to browse parts
   - "Save Current": save the currently displayed QR code image
   - "Save All": save all QR codes to a folder, including `.txt` files with the QR text (these can be re-imported directly when decrypting)

### Decrypting QR codes

1. Switch to the "Read QR" tab and enter the password used for encryption.
2. Add parts in any order:
   - "Add QR Code File(s)": select QR code images (`.png`/`.jpg`) and/or `.txt` files from "Save All"; multi-select supported.
   - Or drag & drop QR code image/text files onto the "Loaded Parts" area (requires `tkinterdnd2`).
   - Or paste a QR code's text into the text field and click "Add". Several texts pasted at once are split automatically.
   - The status label shows "X/Y parts loaded" once at least one part has decrypted (Y is only known at that point, since it's encrypted).
3. "Decrypt and Extract to Folder" is enabled once all parts 1..Y are loaded.
4. Click it and choose an output folder; all recovered files and folder structure are extracted there.

A part that fails to decrypt (wrong password, corrupted, or from a different transfer) is rejected with an explanation when added, rather than only failing at the final decrypt step.

## Command line

The password is asked for without being shown, twice when generating. For scripts, use `--password-file` with a UTF-8 text
file that contains only the password, or `-` to read it from standard input:

```bash
pyqrdataexchange generate -i input_file.txt --password-file password.txt
some-password-manager get backup | pyqrdataexchange generate -i input_file.txt --password-file -
```

Make sure that only you can read the file (`chmod 600 password.txt`).

`-p`/`--password` also works, but isn't recommended: the password ends up in the shell history and
is visible in the process list. The program prints a warning when it is used.

`-v`/`--verbose` is a global flag and must come before the subcommand: `pyqrdataexchange -v generate ...`.

### Generate

```bash
# single file
pyqrdataexchange generate -i input_file.txt

# multiple files and/or a folder, bundled together
pyqrdataexchange generate -i file_a.txt file_b.pdf some_folder/

# custom output prefix
pyqrdataexchange generate -i input_file.txt -o my_qr.png

# also write the QR text(s) to a .txt file
pyqrdataexchange generate -i large_file.pdf --save-texts

# custom max size per QR code
pyqrdataexchange generate -i file.txt --max-size 2000
```

When the content is split into multiple parts, output looks like:

```
input_file_part1_of_3.png
input_file_part2_of_3.png
input_file_part3_of_3.png
input_file_qr_texts.txt  (if --save-texts was used)
```

### Read

`-o`/`--output` is a directory; if given, the QR code(s) are decrypted and extracted into it.

```bash
# print text only, no decryption
pyqrdataexchange read -i qrcode.png

# decrypt and extract
pyqrdataexchange read -i qrcode.png -o restored/

# multiple parts
pyqrdataexchange read -i qr_part*.png -o restored/

# show QR text content
pyqrdataexchange read -i qrcode.png --show-text
```

### Decrypt from text

`-o`/`--output` is required and is a directory.

```bash
pyqrdataexchange decrypt -t "BASE64STRING..." -o restored/
pyqrdataexchange decrypt --text-file qr_texts.txt -o restored/
```

## Size limits

- Default limit per QR code: 2953 bytes, can be lowered with `--max-size`. After encryption/msgpack/base64 overhead, about 2100 bytes of that are compressed payload.
- 10 KB of already compressed content need 5 QR codes at the default size, 1 MB more than 450.
- Hard limits, enforced when generating and when reading: 2953 characters per QR code, 10,000 parts, 256 MiB uncompressed content, 100,000 files and folders.
- From 50 QR codes on, the GUI asks before generating them and the CLI prints a warning.

## Printing

Full-size codes are very dense. Print them large, or use a smaller `--max-size` to get more but
coarser codes:

```bash
pyqrdataexchange generate -i notes.txt --max-size 1000
```

Always read a printed backup back in once before relying on it: photograph or scan the codes, then
restore them into an empty folder. Keep the password somewhere else. Without it, the data is lost.
