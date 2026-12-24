# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

import base64
import io
import os
import random
import tarfile
from pathlib import Path

import msgpack
import pytest

from app import qr_multi_part
from app.crypt_utils import CryptoUtils
from app.qr_multi_part import (
    ArchiveError,
    DecryptionError,
    GenerationCancelled,
    MultiPartQrProcessor,
)


def test_single_small_file_fits_in_one_part(tmp_path, password):
    f = tmp_path / "small.txt"
    f.write_text("hello world")

    qr_strings = MultiPartQrProcessor.serialize_paths([str(f)], password, max_qr_bytes=2953)
    assert len(qr_strings) == 1
    assert MultiPartQrProcessor.is_valid_qr_part(qr_strings[0])

    tar_bytes = MultiPartQrProcessor.deserialize_to_bytes(qr_strings, password)
    extracted = MultiPartQrProcessor.extract_tar(tar_bytes, str(tmp_path / "out"))

    assert len(extracted) == 1
    assert extracted[0].read_text() == "hello world"


def test_is_valid_qr_part_rejects_garbage():
    assert MultiPartQrProcessor.is_valid_qr_part("not a real qr code") is False


def test_multi_part_reassembles_in_any_order(tmp_path, password):
    f = tmp_path / "large.bin"
    f.write_bytes(os.urandom(2_500))

    qr_strings = MultiPartQrProcessor.serialize_paths([str(f)], password, max_qr_bytes=800)
    assert len(qr_strings) > 1

    shuffled = qr_strings.copy()
    random.shuffle(shuffled)

    tar_bytes = MultiPartQrProcessor.deserialize_to_bytes(shuffled, password)
    extracted = MultiPartQrProcessor.extract_tar(tar_bytes, str(tmp_path / "out"))

    assert len(extracted) == 1
    assert extracted[0].read_bytes() == f.read_bytes()


def test_multiple_files_are_bundled_together(tmp_path, password):
    file_a = tmp_path / "a.txt"
    file_b = tmp_path / "b.txt"
    file_a.write_text("file a")
    file_b.write_text("file b")

    qr_strings = MultiPartQrProcessor.serialize_paths(
        [str(file_a), str(file_b)], password, max_qr_bytes=2953
    )

    tar_bytes = MultiPartQrProcessor.deserialize_to_bytes(qr_strings, password)
    extracted = MultiPartQrProcessor.extract_tar(tar_bytes, str(tmp_path / "out"))

    assert {p.name for p in extracted} == {"a.txt", "b.txt"}


def test_whole_folder_preserves_nested_structure(tmp_path, password):
    folder = tmp_path / "myfolder"
    (folder / "subdir").mkdir(parents=True)
    (folder / "root.txt").write_text("root file")
    (folder / "subdir" / "nested.txt").write_text("nested file")

    qr_strings = MultiPartQrProcessor.serialize_paths([str(folder)], password, max_qr_bytes=2953)

    out_dir = tmp_path / "out"
    tar_bytes = MultiPartQrProcessor.deserialize_to_bytes(qr_strings, password)
    extracted = MultiPartQrProcessor.extract_tar(tar_bytes, str(out_dir))

    relnames = {p.relative_to(out_dir) for p in extracted}
    assert relnames == {
        Path("myfolder/root.txt"),
        Path("myfolder/subdir/nested.txt"),
    }


def test_missing_parts_lists_missing_part_numbers(tmp_path, password):
    f = tmp_path / "large.bin"
    f.write_bytes(os.urandom(2_500))
    qr_strings = MultiPartQrProcessor.serialize_paths([str(f)], password, max_qr_bytes=800)
    assert len(qr_strings) > 2

    with pytest.raises(ValueError, match="Missing parts"):
        MultiPartQrProcessor.deserialize_to_bytes(qr_strings[:-1], password)


def test_inconsistent_total_parts_raises(tmp_path, password):
    small = tmp_path / "small.txt"
    small.write_text("x")
    large = tmp_path / "large.bin"
    large.write_bytes(os.urandom(2_500))

    small_parts = MultiPartQrProcessor.serialize_paths([str(small)], password, max_qr_bytes=2953)
    large_parts = MultiPartQrProcessor.serialize_paths([str(large)], password, max_qr_bytes=800)
    assert len(large_parts) > 1

    with pytest.raises(ValueError, match="Inconsistent total_parts"):
        MultiPartQrProcessor.deserialize_to_bytes([small_parts[0], large_parts[0]], password)


def test_wrong_password_raises_decryption_error(tmp_path, password):
    f = tmp_path / "small.txt"
    f.write_text("secret")
    qr_strings = MultiPartQrProcessor.serialize_paths([str(f)], password, max_qr_bytes=2953)

    with pytest.raises(DecryptionError):
        MultiPartQrProcessor.deserialize_to_bytes(qr_strings, "wrong password")


def test_corrupted_qr_text_raises_decryption_error(tmp_path, password):
    f = tmp_path / "small.txt"
    f.write_text("secret")
    qr_strings = MultiPartQrProcessor.serialize_paths([str(f)], password, max_qr_bytes=2953)

    corrupted = qr_strings[0][:-4] + "abcd"
    with pytest.raises(DecryptionError):
        MultiPartQrProcessor.deserialize_to_bytes([corrupted], password)


def test_extract_tar_rejects_path_traversal(tmp_path):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        payload = b"pwned"
        info = tarfile.TarInfo(name="../evil.txt")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))

    out_dir = tmp_path / "out"
    with pytest.raises(ArchiveError, match="Unsafe path"):
        MultiPartQrProcessor.extract_tar(buffer.getvalue(), str(out_dir))

    assert not (tmp_path / "evil.txt").exists()


def make_file(path, content):
    path.parent.mkdir(exist_ok=True)
    path.write_text(content)
    return str(path)


def test_different_files_with_the_same_name_are_refused(tmp_path, password):
    paths = [make_file(tmp_path / "x" / "a.txt", "1"), make_file(tmp_path / "y" / "a.txt", "2")]
    with pytest.raises(ValueError, match="same name.*a.txt"):
        MultiPartQrProcessor.serialize_paths(paths, password, max_qr_bytes=2953)


def test_folders_with_the_same_name_are_only_refused_if_files_collide(tmp_path, password):
    (tmp_path / "x").mkdir()
    (tmp_path / "y").mkdir()
    make_file(tmp_path / "x" / "docs" / "a.txt", "1")
    make_file(tmp_path / "y" / "docs" / "b.txt", "2")
    paths = [str(tmp_path / "x" / "docs"), str(tmp_path / "y" / "docs")]

    texts = MultiPartQrProcessor.serialize_paths(paths, password, max_qr_bytes=2953)
    tar_bytes = MultiPartQrProcessor.deserialize_to_bytes(texts, password)
    extracted = MultiPartQrProcessor.extract_tar(tar_bytes, tmp_path / "out")
    assert sorted(p.name for p in extracted) == ["a.txt", "b.txt"]

    make_file(tmp_path / "y" / "docs" / "a.txt", "3")
    with pytest.raises(ValueError, match="same name.*docs/a.txt"):
        MultiPartQrProcessor.serialize_paths(paths, password, max_qr_bytes=2953)


def test_selecting_the_same_path_twice_adds_it_once(tmp_path, password):
    path = make_file(tmp_path / "x" / "a.txt", "1")
    texts = MultiPartQrProcessor.serialize_paths([path, path], password, max_qr_bytes=2953)
    tar_bytes = MultiPartQrProcessor.deserialize_to_bytes(texts, password)
    assert len(MultiPartQrProcessor.extract_tar(tar_bytes, tmp_path / "out")) == 1


def test_current_directory_is_packed_without_its_own_name(tmp_path, monkeypatch, password):
    make_file(tmp_path / "x" / "a.txt", "1")
    monkeypatch.chdir(tmp_path / "x")
    texts = MultiPartQrProcessor.serialize_paths(["."], password, max_qr_bytes=2953)
    tar_bytes = MultiPartQrProcessor.deserialize_to_bytes(texts, password)
    out = tmp_path / "out"
    assert MultiPartQrProcessor.extract_tar(tar_bytes, out) == [out / "a.txt"]


@pytest.mark.parametrize("max_qr_bytes", [*range(150, 170), *range(440, 475), *range(2940, 2954)])
def test_parts_use_the_available_space_without_exceeding_it(max_qr_bytes, password):
    # The ranges cover the sizes at which msgpack switches to longer headers.
    chunk = os.urandom(MultiPartQrProcessor._max_chunk_size(max_qr_bytes))
    inner = msgpack.packb({"v": 1, "p": 10_000, "t": 10_000, "d": chunk})
    key = CryptoUtils.derive_key(password, bytes(16))
    outer = msgpack.packb({"s": bytes(16), "e": CryptoUtils.encrypt(inner, key)})
    length = len(base64.b64encode(outer))
    assert max_qr_bytes - 8 < length <= max_qr_bytes


def test_too_small_max_size_is_refused():
    for max_qr_bytes in (-1, 0, 100):
        with pytest.raises(ValueError, match="too small"):
            MultiPartQrProcessor._max_chunk_size(max_qr_bytes)


def test_many_parts_need_confirmation(tmp_path, password, monkeypatch):
    monkeypatch.setattr(qr_multi_part, "MANY_PARTS", 3)
    f = tmp_path / "large.bin"
    f.write_bytes(os.urandom(1_500))
    asked = []

    def answer(result):
        return lambda total_parts: asked.append(total_parts) or result

    def generate(max_qr_bytes, callback):
        return MultiPartQrProcessor.serialize_paths([str(f)], password, max_qr_bytes, callback)

    texts = generate(800, answer(True))
    assert asked == [len(texts)]
    with pytest.raises(GenerationCancelled):
        generate(800, answer(False))

    asked.clear()
    assert len(generate(2953, answer(False))) < 3
    assert asked == []
