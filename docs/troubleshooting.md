# Troubleshooting

[Back to the README](../README.md)

**"Password cannot be empty"** — enter a password before generating/reading.

**"No QR code found in image"** — the image may be blurry, low resolution, or rotated by around 45 degrees. Straighten or retake it, or try [`qreader`](../README.md#optional-extras).

**"Decryption failed. Wrong password or corrupted data."** — check the password, and for multi-part transfers, that all parts are loaded.

**"Missing parts: [X, Y, Z]"** — not all parts were loaded; part numbers only become visible after a part decrypts successfully, not from the filename.

**"Decompression failed. Parts may be corrupted or come from different encryption runs."** — each part decrypted individually but doesn't fit together, likely parts from two different generations were mixed. Check that all parts belong to the same transfer.

**GUI window not opening (multi-part)** — check the console for errors, and confirm dependencies are installed.

## Error messages

| Error | Meaning |
|---|---|
| `Missing parts: [2, 4]` | Not all parts were loaded |
| `Inconsistent total_parts across parts` | Parts disagree on total count, likely mixed from different transfers |
| `Decryption failed. Wrong password or corrupted data.` | A part's decryption/authentication failed |
| `Decompression failed. Parts may be corrupted or come from different encryption runs.` | Parts decrypted individually but didn't reassemble into a valid compressed stream |
| `Not a valid QR code text: ...` | The text is too long or doesn't have the structure of this application's QR codes |
| `Malformed part data: ...` | A part decrypted, but its content is invalid or from an unsupported format version |
| `Some parts were given more than once` | The same part was passed twice |
| `Decompressed content is larger than the maximum ...` | The content exceeds the size limit |
| `Unsafe path in archive: ...` | An archive member tried to escape the output folder; nothing was extracted |
| `Archive contains a link: ...` | Symbolic and hard links are refused; nothing was extracted |
| `Several selected files have the same name ...` | Files are stored under their own name, so equal names would overwrite each other; rename one or put them in different folders and select those |
| `Folder contains a symbolic link: ...` | Generating refuses symlinks inside a folder; remove the link or select its target directly |
