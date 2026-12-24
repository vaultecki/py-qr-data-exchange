# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

"""Hostile or malformed input must be refused early, with a clear error and without side effects."""

import base64
import gzip
import io
import lzma
import os
import tarfile
import tracemalloc
import zlib
from pathlib import PurePosixPath, PureWindowsPath

import msgpack
import pytest

from app import qr_multi_part
from app.crypt_utils import CryptoUtils
from app.qr_multi_part import ArchiveError, DecryptionError, MultiPartQrProcessor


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


def test_generate_never_exceeds_the_size_of_a_qr_code(tmp_path, password):
    texts = make_qr_texts(tmp_path, password, size=9000, max_qr_bytes=8000)
    assert max(map(len, texts)) <= qr_multi_part.MAX_QR_TEXT_LENGTH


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
    {**VALID_INNER, "p": True},
    {**VALID_INNER, "t": True},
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


# --- LZMA limits ---

def test_decompression_bomb_is_refused_without_filling_the_memory(password, monkeypatch):
    limit = 1024 * 1024
    monkeypatch.setattr(qr_multi_part, "MAX_ARCHIVE_SIZE", limit)
    # A low preset, because preset 9 alone needs a 64 MB dictionary.
    bomb = lzma.compress(bytes(10 * limit), preset=1)
    assert len(bomb) < 2000  # fits into a single QR code
    text = make_part(password, {**VALID_INNER, "d": bomb})

    tracemalloc.start()
    try:
        with pytest.raises(DecryptionError, match="larger than the maximum"):
            MultiPartQrProcessor.deserialize_to_bytes([text], password)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 5 * limit


def test_content_exactly_at_the_limit_is_accepted(monkeypatch):
    monkeypatch.setattr(qr_multi_part, "MAX_ARCHIVE_SIZE", 1000)
    decompress = MultiPartQrProcessor._decompress
    assert decompress(lzma.compress(bytes(1000))) == bytes(1000)
    with pytest.raises(DecryptionError):
        decompress(lzma.compress(bytes(1001)))


def test_stream_demanding_a_huge_dictionary_is_refused():
    filters = [{"id": lzma.FILTER_LZMA2, "preset": 0, "dict_size": 1 << 20}]
    data = bytearray(lzma.compress(b"x", filters=filters))
    assert MultiPartQrProcessor._decompress(bytes(data)) == b"x"

    # Patch the dictionary size in the block header (the byte after filter id and property size).
    header = 12
    position = data.index(b"\x21\x01", header) + 2
    data[position] = 38  # 2 GiB
    header_size = (data[header] + 1) * 4
    crc = zlib.crc32(data[header:header + header_size - 4])
    data[header + header_size - 4:header + header_size] = crc.to_bytes(4, "little")
    with pytest.raises(DecryptionError) as error:
        MultiPartQrProcessor._decompress(bytes(data))
    assert "limit" in str(error.value.__cause__).lower()


@pytest.mark.parametrize("data", [
    b"",
    b"not xz",
    lzma.compress(b"x")[:-1],
    lzma.compress(b"x") + b"trailing",
    lzma.compress(b"x") * 2,
    lzma.compress(b"x", format=lzma.FORMAT_ALONE),
])
def test_anything_but_one_complete_xz_stream_is_refused(data):
    with pytest.raises(DecryptionError, match="Decompression failed"):
        MultiPartQrProcessor._decompress(data)


def test_generate_refuses_content_that_could_not_be_read_back(
    tmp_path, monkeypatch, password, no_key_derivation
):
    monkeypatch.setattr(qr_multi_part, "MAX_ARCHIVE_SIZE", 20_000)
    with pytest.raises(ValueError, match="too large"):
        make_qr_texts(tmp_path, password, size=30_000)


# --- tar validation ---

def make_tar(*members):
    """Each member is (name, tar type, attributes); regular files contain b"data"."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, member_type, attributes in members:
            info = tarfile.TarInfo(name)
            info.type = member_type
            for key, value in attributes.items():
                setattr(info, key, value)
            if member_type == tarfile.REGTYPE:
                info.size = 4
                tar.addfile(info, io.BytesIO(b"data"))
            else:
                tar.addfile(info)
    return buffer.getvalue()


GOOD_FILE = ("good.txt", tarfile.REGTYPE, {})


def assert_refused(tar_bytes, out, match=None):
    with pytest.raises(ArchiveError, match=match):
        MultiPartQrProcessor.extract_tar(tar_bytes, out)
    assert not out.exists(), "nothing may be written if any part of the archive is refused"


@pytest.mark.parametrize("member_type", [
    tarfile.FIFOTYPE, tarfile.CHRTYPE, tarfile.BLKTYPE, tarfile.CONTTYPE, b"Z",
])
def test_special_files_are_refused(tmp_path, member_type):
    tar_bytes = make_tar(GOOD_FILE, ("special", member_type, {}))
    assert_refused(tar_bytes, tmp_path / "out", "other than files and folders")


def test_sparse_files_are_refused(tmp_path):
    # A few bytes in the archive that would become 1 TB on disk.
    headers = {"GNU.sparse.size": str(2**40), "GNU.sparse.map": f"{2**40 - 4},4"}
    tar_bytes = make_tar(GOOD_FILE, ("sparse", tarfile.REGTYPE, {"pax_headers": headers}))
    assert_refused(tar_bytes, tmp_path / "out", "other than files and folders")


def test_nested_compression_is_refused(tmp_path):
    assert_refused(gzip.compress(make_tar(GOOD_FILE)), tmp_path / "out", "Invalid archive")


def test_damaged_archives_are_refused(tmp_path):
    tar_bytes = make_tar(GOOD_FILE, ("second.txt", tarfile.REGTYPE, {}))
    damaged_header = bytearray(tar_bytes)
    damaged_header[1024] ^= 0xFF  # tarfile alone would silently drop second.txt
    out = tmp_path / "out"
    assert_refused(bytes(damaged_header), out, "damaged")
    assert_refused(tar_bytes[:1024 + 512 + 2], out, "Invalid archive")
    assert_refused(tar_bytes + b"trailing", out, "damaged")
    assert_refused(b"no tar at all", out, "Invalid archive")
    assert_refused(b"", out, "Invalid archive")


def test_too_many_members_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(qr_multi_part, "MAX_ARCHIVE_MEMBERS", 2)
    folders = [(f"d{i}", tarfile.DIRTYPE, {}) for i in range(3)]
    assert_refused(make_tar(*folders), tmp_path / "out", "more than 2")


def test_overlong_names_are_refused(tmp_path):
    assert_refused(make_tar(("a/" * 3000, tarfile.REGTYPE, {})), tmp_path / "out", "too long")


@pytest.mark.parametrize("members", [
    [("x", tarfile.REGTYPE, {}), ("x/y", tarfile.REGTYPE, {})],
    [("x/y", tarfile.REGTYPE, {}), ("x", tarfile.REGTYPE, {})],
    [("x", tarfile.REGTYPE, {}), ("x", tarfile.DIRTYPE, {})],
])
def test_file_used_as_folder_is_refused(tmp_path, members):
    assert_refused(make_tar(*members), tmp_path / "out", "file as a folder")


def test_same_file_twice_keeps_the_last_one(tmp_path):
    # Past releases generate this for two selected files with the same name.
    MultiPartQrProcessor.extract_tar(make_tar(GOOD_FILE, GOOD_FILE), tmp_path / "out")
    assert (tmp_path / "out" / "good.txt").read_bytes() == b"data"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
def test_generate_refuses_special_files(tmp_path, password, no_key_derivation):
    folder = tmp_path / "folder"
    folder.mkdir()
    os.mkfifo(folder / "pipe")
    with pytest.raises(ArchiveError, match="other than files and folders"):
        MultiPartQrProcessor.serialize_paths([str(folder)], password, 2953)


# --- links ---

@pytest.mark.parametrize("member_type", [tarfile.SYMTYPE, tarfile.LNKTYPE])
@pytest.mark.parametrize("target", ["good.txt", "../outside", "/etc/passwd"])
def test_links_are_refused(tmp_path, member_type, target):
    tar_bytes = make_tar(GOOD_FILE, ("link", member_type, {"linkname": target}))
    assert_refused(tar_bytes, tmp_path / "out", "contains a link")


def symlink_or_skip(link, target):
    try:
        link.symlink_to(target)
    except OSError as e:  # Windows without developer mode
        pytest.skip(f"cannot create symlinks: {e}")


def roundtrip(paths, password, out):
    texts = MultiPartQrProcessor.serialize_paths([str(p) for p in paths], password, 2953)
    tar_bytes = MultiPartQrProcessor.deserialize_to_bytes(texts, password)
    return MultiPartQrProcessor.extract_tar(tar_bytes, out)


@pytest.mark.parametrize("target", ["real", "real/file.txt", "missing", "."])
def test_generate_refuses_symlinks_in_folders(tmp_path, password, no_key_derivation, target):
    folder = tmp_path / "folder"
    (folder / "real").mkdir(parents=True)
    (folder / "real" / "file.txt").write_text("x")
    symlink_or_skip(folder / "link", target)
    with pytest.raises(ValueError, match="symbolic link"):
        MultiPartQrProcessor.serialize_paths([str(folder)], password, 2953)


def test_generate_follows_a_selected_symlink(tmp_path, password):
    (tmp_path / "real.txt").write_text("content")
    link = tmp_path / "link.txt"
    symlink_or_skip(link, "real.txt")
    [extracted] = roundtrip([link], password, tmp_path / "out")
    assert extracted.name == "link.txt"
    assert extracted.read_text() == "content"
    assert not extracted.is_symlink()


def test_generate_stores_hard_links_as_regular_files(tmp_path, password):
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "a.txt").write_text("content")
    os.link(folder / "a.txt", folder / "b.txt")
    extracted = roundtrip([folder], password, tmp_path / "out")
    assert sorted((p.name, p.read_text()) for p in extracted) == [
        ("a.txt", "content"), ("b.txt", "content"),
    ]


# --- path traversal ---

@pytest.mark.parametrize("name", [
    "../evil.txt", "a/../../evil.txt", "a/../evil.txt", "..", "/evil.txt", "//evil.txt",
])
@pytest.mark.parametrize("member_type", [tarfile.REGTYPE, tarfile.DIRTYPE])
def test_path_traversal_is_refused(tmp_path, name, member_type):
    tar_bytes = make_tar(GOOD_FILE, (name, member_type, {}))
    assert_refused(tar_bytes, tmp_path / "out", "Unsafe path")
    assert not (tmp_path / "evil.txt").exists()


@pytest.mark.parametrize("name", [
    "..\\evil.txt", "a\\..\\..\\evil.txt", "C:\\evil.txt", "C:evil.txt", "\\evil.txt",
    "\\\\server\\share\\evil.txt", "file.txt:stream",
])
def test_windows_paths_are_only_dangerous_on_windows(name):
    assert not MultiPartQrProcessor._is_safe_name(name, PureWindowsPath)
    assert MultiPartQrProcessor._is_safe_name(name, PurePosixPath)


@pytest.mark.parametrize("path_type", [PurePosixPath, PureWindowsPath])
def test_harmless_names_are_accepted(path_type):
    for name in ["", "a.txt", "a/b.txt", "..a/b..", "...", "Ümlaut mit Leerzeichen.txt"]:
        assert MultiPartQrProcessor._is_safe_name(name, path_type)
    assert not MultiPartQrProcessor._is_safe_name("a\0b", path_type)


def test_existing_symlink_in_output_folder_is_not_followed_outside(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    out = tmp_path / "out"
    out.mkdir()
    symlink_or_skip(out / "link", outside)
    tar_bytes = make_tar(GOOD_FILE, ("link/evil.txt", tarfile.REGTYPE, {}))
    with pytest.raises(ArchiveError, match="Unsafe path"):
        MultiPartQrProcessor.extract_tar(tar_bytes, out)
    assert not list(outside.iterdir())
    assert not (out / "good.txt").exists()


# --- strict input checks ---

@pytest.mark.parametrize("character", ["#", "!", "-", "_", "\0", "ä"])
def test_invalid_base64_characters_are_refused(tmp_path, password, monkeypatch, character):
    text = make_qr_texts(tmp_path, password)[0]
    monkeypatch.setattr(
        CryptoUtils, "derive_key", lambda *a, **k: pytest.fail("not refused early enough")
    )
    for damaged in (character + text, text[:50] + character + text[50:], text + character):
        assert MultiPartQrProcessor.is_valid_qr_part(damaged) is False
        with pytest.raises(DecryptionError, match="Not a valid QR code text"):
            MultiPartQrProcessor.decrypt_part(damaged, password)


def test_folders_with_data_are_refused(tmp_path):
    tar_bytes = make_tar(GOOD_FILE, ("folder", tarfile.DIRTYPE, {"size": 512}))
    assert_refused(tar_bytes, tmp_path / "out", "unexpected data")


@pytest.mark.parametrize("as_folder", [True, False])
def test_generate_refuses_too_much_content_before_reading_it(
    tmp_path, monkeypatch, password, as_folder
):
    folder = tmp_path / "folder"
    folder.mkdir()
    files = [folder / "a.bin", folder / "b.bin"]
    for file in files:
        # Sparse, so this takes no disk space. Each file alone is within the limit.
        with file.open("wb") as f:
            f.truncate(qr_multi_part.MAX_ARCHIVE_SIZE // 2 + 1)
    monkeypatch.setattr(
        qr_multi_part.tarfile, "open", lambda *a, **k: pytest.fail("not refused early enough")
    )
    paths = [str(folder)] if as_folder else [str(f) for f in files]
    with pytest.raises(ValueError, match="too large"):
        MultiPartQrProcessor.serialize_paths(paths, password, 2953)


def test_generate_counts_files_before_reading_them(tmp_path, monkeypatch, password):
    folder = tmp_path / "folder"
    (folder / "sub").mkdir(parents=True)
    (folder / "a").touch()
    (folder / "sub" / "b").touch()

    monkeypatch.setattr(qr_multi_part, "MAX_ARCHIVE_MEMBERS", 4)
    assert len(roundtrip([folder], password, tmp_path / "out")) == 2

    monkeypatch.setattr(qr_multi_part, "MAX_ARCHIVE_MEMBERS", 3)
    monkeypatch.setattr(
        qr_multi_part.tarfile, "open", lambda *a, **k: pytest.fail("not refused early enough")
    )
    with pytest.raises(ValueError, match="more than 3 files and folders"):
        MultiPartQrProcessor.serialize_paths([str(folder)], password, 2953)


def test_generate_counts_individually_selected_files(tmp_path, monkeypatch, password):
    paths = [tmp_path / name for name in "abcd"]
    for path in paths:
        path.touch()
    monkeypatch.setattr(qr_multi_part, "MAX_ARCHIVE_MEMBERS", 3)
    assert len(roundtrip(paths[:3], password, tmp_path / "out")) == 3

    monkeypatch.setattr(
        qr_multi_part.tarfile, "open", lambda *a, **k: pytest.fail("not refused early enough")
    )
    with pytest.raises(ValueError, match="more than 3 files and folders"):
        MultiPartQrProcessor.serialize_paths([str(p) for p in paths], password, 2953)


@pytest.fixture
def largest_buffer(monkeypatch):
    """Records how large the archive got in memory."""
    sizes = [0]
    original = qr_multi_part._LimitedBuffer.write

    def write(self, data):
        result = original(self, data)
        sizes[0] = max(sizes[0], self.tell())
        return result

    monkeypatch.setattr(qr_multi_part._LimitedBuffer, "write", write)
    return sizes


def test_generate_stops_when_only_metadata_exceeds_the_limit(
    tmp_path, monkeypatch, password, no_key_derivation, largest_buffer
):
    folder = tmp_path / "folder"
    folder.mkdir()
    for number in range(100):
        (folder / f"{number}_{'long_name' * 15}").touch()  # needs extra pax headers
    limit = 20_000
    monkeypatch.setattr(qr_multi_part, "MAX_ARCHIVE_SIZE", limit)
    with pytest.raises(ValueError, match="too large"):
        MultiPartQrProcessor.serialize_paths([str(folder)], password, 2953)
    assert 0 < largest_buffer[0] <= limit


def test_generate_stops_when_a_file_grows_after_the_check(
    tmp_path, monkeypatch, password, no_key_derivation, largest_buffer
):
    file = tmp_path / "growing.bin"
    file.write_bytes(b"small")
    limit = 20_000
    monkeypatch.setattr(qr_multi_part, "MAX_ARCHIVE_SIZE", limit)
    original = MultiPartQrProcessor._check_input

    def check_then_grow(paths):
        original(paths)
        file.write_bytes(bytes(50 * limit))

    monkeypatch.setattr(MultiPartQrProcessor, "_check_input", check_then_grow)
    with pytest.raises(ValueError, match="too large"):
        MultiPartQrProcessor.serialize_paths([str(file)], password, 2953)
    assert 0 < largest_buffer[0] <= limit


def test_archive_exactly_at_the_limit_can_be_generated(tmp_path, monkeypatch, password):
    file = tmp_path / "file.bin"
    file.write_bytes(bytes(5000))
    monkeypatch.setattr(qr_multi_part, "MAX_ARCHIVE_SIZE", tarfile.RECORDSIZE)
    assert len(roundtrip([file], password, tmp_path / "out")) == 1
