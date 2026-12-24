# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

import base64
import datetime
import random
import sys

import pypdfium2
import pytest
import qrcode
from PIL import Image, ImageDraw, ImageFilter

from app import cli, print_pdf, service
from app.print_pdf import PrintDetails


def render(pdf, dpi):
    """Returns the pages as images, like a scanner would."""
    document = pypdfium2.PdfDocument(pdf)
    return [page.render(scale=dpi / 72).to_pil().convert("L") for page in document]


def page_text(pdf, page=0):
    return pypdfium2.PdfDocument(pdf)[page].get_textpage().get_text_range()


def make_qr(text="x"):
    return qrcode.make(text, error_correction=service.PRINT_ERROR_CORRECTION)


def run_cli(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["pyqrdataexchange", *map(str, args)])
    return cli.main()


def test_print_and_restore(tmp_path, monkeypatch, password):
    source = tmp_path / "keys.bin"
    source.write_bytes(random.Random(1).randbytes(1500))
    password_file = tmp_path / "password.txt"
    password_file.write_text(password)

    assert run_cli(
        monkeypatch, "generate", "-i", source, "--print", "--password-file", password_file
    ) == 0
    pages = render(tmp_path / "keys.pdf", 200)
    assert len(pages) == 3
    assert not list(tmp_path.glob("*.png"))

    scans = []
    for i, page in enumerate(reversed(pages)):
        scans.append(tmp_path / f"scan{i}.jpg")
        page.save(scans[-1])
    restored = tmp_path / "restored"
    assert run_cli(
        monkeypatch, "read", "-i", *scans, "-o", restored, "--password-file", password_file
    ) == 0
    assert (restored / "keys.bin").read_bytes() == source.read_bytes()


def rotate(page):
    return page.rotate(3, expand=True, fillcolor=255, resample=Image.Resampling.BICUBIC)


def blur(page):
    return page.filter(ImageFilter.GaussianBlur(0.3 * page.width / 210))  # 0.3 mm


def stain(page):
    # A spot with a diameter of 5 cm, which hides about 6 % of the code
    mm = page.width / 210
    page = page.copy()
    ImageDraw.Draw(page).ellipse((90 * mm, 90 * mm, 140 * mm, 140 * mm), fill=110)
    return page


@pytest.mark.parametrize("dpi", [150, 300])
@pytest.mark.parametrize("damage", [
    [], [rotate], [blur], [stain], [stain, blur, rotate],
], ids=["clean", "rotated", "blurred", "stained", "all"])
def test_damaged_pages_are_readable(tmp_path, monkeypatch, dpi, damage):
    monkeypatch.setitem(sys.modules, "qreader", None)  # makes the import fail
    path = tmp_path / "scan.png"
    for seed in range(3):
        data = random.Random(seed).randbytes(service.PRINT_DEFAULT_BYTES // 4 * 3)
        text = base64.b64encode(data).decode()
        [page] = render(print_pdf.create_pdf([make_qr(text)]), dpi)
        for change in damage:
            page = change(page)
        page.save(path)
        assert service.read_qr_from_image(str(path)) == text


def test_pages_reveal_nothing_by_default():
    pdf = print_pdf.create_pdf([make_qr(), make_qr()])
    today = datetime.date.today().isoformat()

    for page in (0, 1):
        text = page_text(pdf, page)
        assert "How to restore the files" in text
        assert "PNG or JPG" in text
        assert today not in text
        assert " of 2" not in text
    assert not any(pypdfium2.PdfDocument(pdf).get_metadata_dict().values())


def test_details_are_printed_on_request():
    title = 'Schl\u00fcssel (Server) \\ "\u20ac"'
    pdf = print_pdf.create_pdf([make_qr(), make_qr()], PrintDetails(title, True, True))

    text = page_text(pdf, 1)
    assert title in text
    assert datetime.date.today().isoformat() in text
    assert "Part 2 of 2" in text


def test_longest_title_fits_on_the_page():
    details = PrintDetails("W" * print_pdf.MAX_TITLE_LENGTH)
    page = pypdfium2.PdfDocument(print_pdf.create_pdf([make_qr()], details))[0]
    text = page.get_textpage()
    assert text.get_text_range().startswith(details.title)
    right = max(text.get_charbox(i)[2] for i in range(len(details.title)))
    assert right <= page.get_width() - print_pdf.MARGIN


@pytest.mark.parametrize("title", ["x" * 61, "\u041a\u043b\u044e\u0447", "two\nlines"])
def test_unsuitable_titles_are_refused(title):
    with pytest.raises(ValueError, match="title"):
        PrintDetails(title)


@pytest.mark.parametrize(("args", "message"), [
    (["--print", "--max-size", "1664"], "the maximum is 1663"),
    (["--title", "x"], "only be used with --print"),
    (["--date"], "only be used with --print"),
    (["--part-numbers"], "only be used with --print"),
    (["--print", "--title", "x" * 61], "longer than 60"),
])
def test_invalid_options_are_refused(tmp_path, monkeypatch, caplog, password, args, message):
    source = tmp_path / "file.txt"
    source.write_text("x")

    assert run_cli(monkeypatch, "generate", "-i", source, "-p", password, *args) == 1

    assert message in caplog.text
    assert list(tmp_path.iterdir()) == [source]


def test_largest_print_size_fits(tmp_path, password):
    source = tmp_path / "file.bin"
    source.write_bytes(random.Random(1).randbytes(3000))
    images, texts = service.generate_qr_from_paths(
        [str(source)], password, 1663, error_correction=service.PRINT_ERROR_CORRECTION
    )
    assert 1650 < len(texts[0]) <= 1663
    assert len(images) == len(texts)


def test_print_does_not_overwrite_an_input_pdf(tmp_path, monkeypatch, password):
    source = tmp_path / "document.pdf"
    source.write_bytes(b"original")

    assert run_cli(monkeypatch, "generate", "-i", source, "--print", "-p", password) == 1

    assert source.read_bytes() == b"original"
