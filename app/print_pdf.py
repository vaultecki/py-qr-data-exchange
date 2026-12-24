# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

"""
Writes QR codes into an A4 PDF for printing, one per page.

The few PDF features needed are written directly: the QR codes stay free of
compression artifacts, and the text stays sharp at every printer resolution.
"""

import datetime
import zlib
from collections.abc import Sequence
from dataclasses import dataclass

from PIL import Image

POINTS_PER_MM = 72 / 25.4
PAGE_WIDTH, PAGE_HEIGHT = 210 * POINTS_PER_MM, 297 * POINTS_PER_MM
QR_SIZE = 180 * POINTS_PER_MM
MARGIN = (PAGE_WIDTH - QR_SIZE) / 2
TEXT_LEFT = MARGIN + 12  # the QR code has a white border

MAX_TITLE_LENGTH = 60
VISIBLE_DETAILS_NOTE = "Title, date and part numbers can be read without the password."

INSTRUCTIONS = (
    "How to restore the files",
    "1. Scan or photograph every page and save it as a PNG or JPG image, one page per image.",
    "    PDF files cannot be read by the program.",
    "2. Get PyQrDataExchange: https://github.com/vaultecki/py-qr-data-exchange",
    '3. Open "Read QR", enter the password and add the images of all pages in any order.',
    '4. Click "Decrypt and Extract to Folder".',
    "All pages and the password are needed. Without the password, the data cannot be recovered.",
)


@dataclass(frozen=True)
class PrintDetails:
    """What is printed next to the QR codes. Everything here is readable without the password."""

    title: str = ""
    date: bool = False
    part_numbers: bool = False

    def __post_init__(self):
        if len(self.title) > MAX_TITLE_LENGTH:
            raise ValueError(f"The title is longer than {MAX_TITLE_LENGTH} characters")
        try:
            self.title.encode("cp1252")
        except UnicodeEncodeError as e:
            raise ValueError(
                f"The title contains a character that cannot be printed: {self.title[e.start]!r}"
            ) from e
        if not self.title.isprintable():
            raise ValueError("The title contains control characters")


def _text(x: float, y: float, size: float, text: str, font: str = "Regular") -> bytes:
    # Hexadecimal strings need no escaping.
    encoded = text.encode("cp1252").hex()
    return f"BT /{font} {size:.2f} Tf {x:.2f} {y:.2f} Td <{encoded}> Tj ET\n".encode("ascii")


def _page_content(details: PrintDetails, part: int, total: int) -> bytes:
    content = b""
    y = PAGE_HEIGHT - MARGIN
    if details.title:
        # No character is wider than the font size, so the title always fits.
        size = min(18, (PAGE_WIDTH - 2 * TEXT_LEFT) / len(details.title))
        content += _text(TEXT_LEFT, y - 14, size, details.title, "Bold")
    small_print = []
    if details.date:
        small_print.append(datetime.date.today().isoformat())
    if details.part_numbers:
        small_print.append(f"Part {part} of {total}")
    if small_print:
        content += _text(TEXT_LEFT, y - 32, 11, "    ".join(small_print))

    y -= 40 + QR_SIZE
    content += f"q {QR_SIZE:.2f} 0 0 {QR_SIZE:.2f} {MARGIN:.2f} {y:.2f} cm /QR Do Q\n".encode()

    y -= 20
    for i, line in enumerate(INSTRUCTIONS):
        content += _text(TEXT_LEFT, y, 10.5, line, "Regular" if i else "Bold")
        y -= 16
    return content


def create_pdf(qr_images: Sequence[Image.Image], details: PrintDetails | None = None) -> bytes:
    """Returns an A4 PDF with one QR code per page. By default it contains no details."""
    details = details or PrintDetails()
    pdf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}

    def add(number: int, dictionary: str, stream: bytes | None = None) -> None:
        offsets[number] = len(pdf)
        pdf.extend(f"{number} 0 obj\n".encode())
        if stream is None:
            pdf.extend(f"<< {dictionary} >>\n".encode())
        else:
            packed = zlib.compress(stream, 9)
            pdf.extend(
                f"<< {dictionary} /Filter /FlateDecode /Length {len(packed)} >>\nstream\n".encode()
            )
            pdf.extend(packed + b"\nendstream\n")
        pdf.extend(b"endobj\n")

    total = len(qr_images)
    # Objects 1 to 4 are shared, then every page has three: page, content, QR code
    pages = [5 + 3 * i for i in range(total)]
    add(1, "/Type /Catalog /Pages 2 0 R")
    kids = " ".join(f"{page} 0 R" for page in pages)
    add(2, f"/Type /Pages /Count {total} /Kids [{kids}]")
    font = "/Type /Font /Subtype /Type1 /Encoding /WinAnsiEncoding /BaseFont"
    add(3, f"{font} /Helvetica")
    add(4, f"{font} /Helvetica-Bold")

    for i, (page, qr_image) in enumerate(zip(pages, qr_images, strict=True), 1):
        add(
            page,
            f"/Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_WIDTH:.2f} {PAGE_HEIGHT:.2f}] "
            f"/Contents {page + 1} 0 R /Resources << "
            f"/Font << /Regular 3 0 R /Bold 4 0 R >> /XObject << /QR {page + 2} 0 R >> >>",
        )
        add(page + 1, "", _page_content(details, i, total))
        pixels = qr_image.convert("1")
        add(
            page + 2,
            f"/Type /XObject /Subtype /Image /Width {pixels.width} /Height {pixels.height} "
            "/ColorSpace /DeviceGray /BitsPerComponent 1",
            pixels.tobytes(),
        )

    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets) + 1}\n0000000000 65535 f \n".encode())
    for number in sorted(offsets):
        pdf.extend(f"{offsets[number]:010} 00000 n \n".encode())
    pdf.extend(
        f"trailer\n<< /Size {len(offsets) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(pdf)
