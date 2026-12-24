# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

"""Hostile or malformed input must be refused early, with a clear error and without side effects."""

import os

import pytest

from app import qr_multi_part
from app.qr_multi_part import DecryptionError, MultiPartQrProcessor


@pytest.fixture
def no_key_derivation(monkeypatch):
    """Fails the test if the expensive Argon2i run is reached."""
    def fail(*args, **kwargs):
        pytest.fail("input should have been refused before key derivation")

    monkeypatch.setattr(qr_multi_part.crypt_utils.CryptoUtils, "derive_key", fail)


def make_qr_texts(tmp_path, password, size=50, max_qr_bytes=2953):
    f = tmp_path / "input.bin"
    f.write_bytes(os.urandom(size))
    return MultiPartQrProcessor.serialize_paths([str(f)], password, max_qr_bytes)


# --- size limits ---

def test_oversized_qr_text_is_refused(password, no_key_derivation):
    text = "A" * (qr_multi_part.MAX_QR_TEXT_LENGTH + 1)
    assert MultiPartQrProcessor.is_valid_qr_part(text) is False
    with pytest.raises(DecryptionError, match="too long"):
        MultiPartQrProcessor.decrypt_part(text, password)


def test_line_breaks_in_pasted_text_do_not_count(tmp_path, password):
    text = make_qr_texts(tmp_path, password, size=1900)[0]
    wrapped = "\r\n".join(text) + "\n"
    assert len(wrapped) > qr_multi_part.MAX_QR_TEXT_LENGTH
    assert MultiPartQrProcessor.decrypt_part(wrapped, password)["p"] == 1


def test_too_many_qr_texts_are_refused(monkeypatch, password, no_key_derivation):
    monkeypatch.setattr(qr_multi_part, "MAX_TOTAL_PARTS", 3)
    with pytest.raises(ValueError, match="Too many QR codes"):
        MultiPartQrProcessor.deserialize_to_bytes(["x"] * 4, password)


def test_generate_refuses_more_parts_than_can_be_read(
    tmp_path, monkeypatch, password, no_key_derivation
):
    monkeypatch.setattr(qr_multi_part, "MAX_TOTAL_PARTS", 3)
    with pytest.raises(ValueError, match="too large"):
        make_qr_texts(tmp_path, password, size=5000, max_qr_bytes=800)


def test_generate_refuses_parts_larger_than_a_qr_code(tmp_path, password):
    with pytest.raises(ValueError, match="too large"):
        make_qr_texts(tmp_path, password, size=9000, max_qr_bytes=8000)
