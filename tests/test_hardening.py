# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

"""Hostile or malformed input must be refused early, with a clear error and without side effects."""

import base64
import os

import msgpack
import pytest

from app import qr_multi_part
from app.crypt_utils import CryptoUtils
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


# --- msgpack validation ---

VALID_OUTER = {"s": b"s" * 16, "e": b"e" * 100}
VALID_INNER = {"v": 1, "p": 1, "t": 1, "d": b"chunk"}


def without(data, key):
    return {k: v for k, v in data.items() if k != key}


def make_part(password, inner):
    """Builds a correctly encrypted part, like a sender who knows the password could."""
    salt = CryptoUtils.generate_salt()
    packed = inner if isinstance(inner, bytes) else msgpack.packb(inner)
    encrypted = CryptoUtils.encrypt(packed, CryptoUtils.derive_key(password, salt))
    return base64.b64encode(msgpack.packb({"s": salt, "e": encrypted})).decode()


@pytest.mark.parametrize("outer", [
    b"",
    b"\xc1",
    msgpack.packb(VALID_OUTER)[:-1],
    msgpack.packb(VALID_OUTER) + b"\x00",
    b"\x91" * 2000,
    msgpack.packb([1, 2]),
    msgpack.packb({}),
    msgpack.packb(without(VALID_OUTER, "s")),
    msgpack.packb({**VALID_OUTER, "x": 1}),
    msgpack.packb({**VALID_OUTER, "s": b"short"}),
    msgpack.packb({**VALID_OUTER, "s": "s" * 16}),
    msgpack.packb({**VALID_OUTER, "e": b"e" * 40}),
    msgpack.packb({**VALID_OUTER, "e": "e" * 100}),
    msgpack.packb({**VALID_OUTER, "e": msgpack.ExtType(5, b"e" * 100)}),
])
def test_malformed_outer_data_is_refused(password, no_key_derivation, outer):
    text = base64.b64encode(outer).decode()
    assert MultiPartQrProcessor.is_valid_qr_part(text) is False
    with pytest.raises(DecryptionError, match="Not a valid QR code text"):
        MultiPartQrProcessor.decrypt_part(text, password)


def test_valid_inner_data_is_accepted(password):
    assert MultiPartQrProcessor.decrypt_part(make_part(password, VALID_INNER), password) == (
        VALID_INNER
    )


@pytest.mark.parametrize("inner", [
    b"\xc1",
    [1, 1, 1, b"chunk"],
    without(VALID_INNER, "d"),
    {**VALID_INNER, "x": 1},
    {**VALID_INNER, "v": 2},
    {**VALID_INNER, "v": True},
    {**VALID_INNER, "p": 0},
    {**VALID_INNER, "p": -1},
    {**VALID_INNER, "p": 2},
    {**VALID_INNER, "p": 1.0},
    {**VALID_INNER, "p": "1"},
    {**VALID_INNER, "t": 0},
    {**VALID_INNER, "t": 2**63},
    {**VALID_INNER, "d": b""},
    {**VALID_INNER, "d": "chunk"},
    {**VALID_INNER, "d": [1]},
])
def test_malformed_inner_data_is_refused(password, inner):
    with pytest.raises(DecryptionError, match="Malformed part data"):
        MultiPartQrProcessor.decrypt_part(make_part(password, inner), password)


def test_duplicate_parts_are_refused(tmp_path, password):
    texts = make_qr_texts(tmp_path, password)
    with pytest.raises(ValueError, match="more than once"):
        MultiPartQrProcessor.deserialize_to_bytes(texts * 2, password)
