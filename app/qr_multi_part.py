# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

import base64
import io
import logging
import lzma
import math
import tarfile
from collections.abc import Sequence
from pathlib import Path

import msgpack
import nacl.secret
import nacl.utils

from app import crypt_utils

logger = logging.getLogger(__name__)

# Aggressive preset for best compression ratio (this is done once per generation, not per part).
LZMA_PRESET = 9 | lzma.PRESET_EXTREME

FORMAT_VERSION = 1

# Capacity of the largest possible QR code (version 40, error correction L, byte mode).
MAX_QR_TEXT_LENGTH = 2953
# Every part costs a full Argon2i run, so this is already close to an hour of key derivation.
MAX_TOTAL_PARTS = 10_000
# LZMA can expand a single QR code to more than 10 MB, so a handful could fill up the memory.
MAX_ARCHIVE_SIZE = 256 * 1024 * 1024
# Decoding our own preset needs about 65 MB; the stream itself could demand up to 4 GB.
LZMA_MEMORY_LIMIT = 128 * 1024 * 1024

DECOMPRESSION_ERROR = (
    "Decompression failed. Parts may be corrupted or come from different encryption runs."
)


class DecryptionError(Exception):
    """Raised when a part cannot be decrypted (wrong password or corrupted data)."""
    pass


class MultiPartQrProcessor:
    """
    Packs one or more files/directories into a set of QR-code strings and back.

    Every QR code is fully self-contained: its own random salt, its own
    independently derived Argon2i key, its own NaCl SecretBox encryption.
    The part/total-part bookkeeping ('v', 'p', 't', 'd') lives *inside* the
    ciphertext, not next to it, so nothing about the split is visible without
    the password. A single-file, single-part transfer is simply the case
    where t == 1 -- there's no separate "single-part" format anymore.
    """

    @staticmethod
    def _build_tar(paths: Sequence[str]) -> bytes:
        """Bundles the given files/directories into an in-memory tar archive."""
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as tar:
            for path in paths:
                p = Path(path)
                tar.add(str(p), arcname=p.name)
        return buffer.getvalue()

    @staticmethod
    def _max_chunk_size(max_qr_bytes: int) -> int:
        """
        Computes how many raw (compressed) bytes fit into a single QR code's
        'd' field, accounting for msgpack + NaCl + base64 overhead.

        Uses a throwaway key only to measure ciphertext size (SecretBox
        overhead only depends on key length, not its value) -- no Argon2i
        needed just for this estimate.
        """
        dummy_key = nacl.utils.random(nacl.secret.SecretBox.KEY_SIZE)
        dummy_salt = crypt_utils.CryptoUtils.generate_salt()
        # Worst-case placeholder p/t so msgpack's int encoding overhead isn't underestimated.
        placeholder_inner = msgpack.packb({"v": 1, "p": 999_999_999, "t": 999_999_999, "d": b""})
        dummy_encrypted = crypt_utils.CryptoUtils.encrypt(data=placeholder_inner, key=dummy_key)
        dummy_outer = msgpack.packb({"s": dummy_salt, "e": dummy_encrypted})
        overhead_b64_len = len(base64.b64encode(dummy_outer))

        budget = max_qr_bytes - overhead_b64_len
        if budget <= 0:
            raise ValueError(f"max_qr_bytes={max_qr_bytes} is too small to fit even an empty part")

        # base64 expands raw bytes ~4/3; leave a safety margin rather than
        # solving the exact byte boundary.
        max_chunk = math.floor(budget * 0.70)
        if max_chunk <= 0:
            raise ValueError(f"max_qr_bytes={max_qr_bytes} is too small to fit any data")
        return max_chunk

    @classmethod
    def serialize_paths(cls, paths: Sequence[str], password: str, max_qr_bytes: int) -> list[str]:
        """
        Packs the given files/directories into one or more QR code strings.

        Args:
            paths: Files and/or directories to bundle.
            password: Password for encryption.
            max_qr_bytes: Maximum size (base64 chars) per QR code.

        Returns:
            List of QR code strings (length 1 if everything fits in one QR code).
        """
        if not paths:
            raise ValueError("No input paths provided")

        tar_bytes = cls._build_tar(paths)
        if len(tar_bytes) > MAX_ARCHIVE_SIZE:
            raise ValueError(
                f"Content is too large: {len(tar_bytes)} bytes, maximum is {MAX_ARCHIVE_SIZE}"
            )
        compressed = lzma.compress(tar_bytes, preset=LZMA_PRESET)
        logger.info(
            f"Packed {len(paths)} path(s): "
            f"{len(tar_bytes)} bytes tar -> {len(compressed)} bytes (lzma)"
        )

        max_chunk = cls._max_chunk_size(max_qr_bytes)
        total_parts = max(1, math.ceil(len(compressed) / max_chunk))
        if total_parts > MAX_TOTAL_PARTS:
            raise ValueError(
                f"Content is too large: it would need {total_parts} QR codes, "
                f"maximum is {MAX_TOTAL_PARTS}"
            )

        size_limit = min(max_qr_bytes, MAX_QR_TEXT_LENGTH)
        qr_strings = []
        for i in range(total_parts):
            chunk = compressed[i * max_chunk:(i + 1) * max_chunk]
            part_number = i + 1

            inner = msgpack.packb(
                {"v": FORMAT_VERSION, "p": part_number, "t": total_parts, "d": chunk}
            )

            salt = crypt_utils.CryptoUtils.generate_salt()
            key = crypt_utils.CryptoUtils.derive_key(password=password, salt=salt)
            encrypted = crypt_utils.CryptoUtils.encrypt(data=inner, key=key)
            outer = msgpack.packb({"s": salt, "e": encrypted})

            qr_string = base64.b64encode(outer).decode("ascii")
            if len(qr_string) > size_limit:
                raise ValueError(
                    f"Part {part_number} is too large at {len(qr_string)} bytes. "
                    f"Maximum size: {size_limit} bytes"
                )

            qr_strings.append(qr_string)
            logger.debug(f"Part {part_number}/{total_parts} created ({len(qr_string)} bytes)")

        logger.info(f"Created {total_parts} QR code(s)")
        return qr_strings

    @staticmethod
    def _decode_base64(qr_string: str) -> bytes:
        """Decodes a QR code's text, refusing anything that cannot have come from a QR code."""
        # Pasted texts may contain line breaks, which don't count towards the limit.
        text = "".join(qr_string.split())
        if len(text) > MAX_QR_TEXT_LENGTH:
            raise ValueError(
                f"QR code text is too long: {len(text)} characters, "
                f"maximum is {MAX_QR_TEXT_LENGTH}"
            )
        return base64.b64decode(text)

    @staticmethod
    def _unpack_map(packed: bytes, expected_keys: set[str]) -> dict:
        """Unpacks a flat msgpack map that must have exactly the expected keys."""
        try:
            data = msgpack.unpackb(
                packed, max_map_len=len(expected_keys), max_array_len=0, max_ext_len=0
            )
        except (msgpack.exceptions.UnpackException, ValueError, TypeError) as e:
            raise ValueError("invalid msgpack data") from e

        if not isinstance(data, dict) or set(data) != expected_keys:
            raise ValueError("unexpected data structure")
        return data

    @classmethod
    def _unpack_outer(cls, qr_string: str) -> tuple[bytes, bytes]:
        """Returns the validated (salt, encrypted) fields that are visible without the password."""
        outer = cls._unpack_map(cls._decode_base64(qr_string), {"s", "e"})
        salt, encrypted = outer["s"], outer["e"]

        crypt_utils.CryptoUtils.validate_salt(salt)
        min_length = nacl.secret.SecretBox.NONCE_SIZE + nacl.secret.SecretBox.MACBYTES
        if not isinstance(encrypted, bytes) or len(encrypted) <= min_length:
            raise ValueError("invalid encrypted data")
        return salt, encrypted

    @classmethod
    def _unpack_inner(cls, packed: bytes) -> dict:
        """Returns the validated {'v', 'p', 't', 'd'} dict of a decrypted part."""
        inner = cls._unpack_map(packed, {"v", "p", "t", "d"})
        version, part_number, total_parts = inner["v"], inner["p"], inner["t"]

        # type() instead of isinstance(), because bool is a subclass of int.
        if any(type(value) is not int for value in (version, part_number, total_parts)):
            raise ValueError("version and part numbers must be integers")
        if version != FORMAT_VERSION:
            raise ValueError(f"unsupported format version {version}")
        if not 1 <= part_number <= total_parts <= MAX_TOTAL_PARTS:
            raise ValueError(f"invalid part number {part_number} of {total_parts}")
        if not isinstance(inner["d"], bytes) or not inner["d"]:
            raise ValueError("invalid chunk data")
        return inner

    @classmethod
    def is_valid_qr_part(cls, qr_string: str) -> bool:
        """Structural check only (no password needed): does this look like one of our QR codes?"""
        try:
            cls._unpack_outer(qr_string)
            return True
        except Exception:
            return False

    @classmethod
    def decrypt_part(cls, qr_string: str, password: str) -> dict:
        """
        Decrypts a single QR code string on its own, returning its validated
        inner {'v', 'p', 't', 'd'} dict. Useful to learn a part's number/total-part
        count (or just to validate a password) without needing every part.
        """
        try:
            salt, encrypted = cls._unpack_outer(qr_string)
        except ValueError as e:
            raise DecryptionError(f"Not a valid QR code text: {e}") from e

        try:
            key = crypt_utils.CryptoUtils.derive_key(password=password, salt=salt)
            inner_bytes = crypt_utils.CryptoUtils.decrypt(encrypted_data=encrypted, key=key)
        except (crypt_utils.CryptoError, ValueError) as e:
            raise DecryptionError("Decryption failed. Wrong password or corrupted data.") from e

        try:
            return cls._unpack_inner(inner_bytes)
        except ValueError as e:
            raise DecryptionError(f"Malformed part data: {e}") from e

    @classmethod
    def deserialize_to_bytes(cls, qr_texts: Sequence[str], password: str) -> bytes:
        """
        Reassembles QR code strings (in any order) back into the original tar bytes.

        Args:
            qr_texts: List of QR code strings.
            password: Password for decryption.

        Returns:
            The decompressed tar archive bytes.
        """
        if not qr_texts:
            raise ValueError("No QR codes provided")
        # Checked up front, before spending an Argon2i run on every one of them.
        if len(qr_texts) > MAX_TOTAL_PARTS:
            raise ValueError(f"Too many QR codes: {len(qr_texts)}, maximum is {MAX_TOTAL_PARTS}")

        parts = [cls.decrypt_part(qr_text, password) for qr_text in qr_texts]

        total_parts = parts[0]["t"]
        for part in parts:
            if part["t"] != total_parts:
                raise ValueError("Inconsistent total_parts across parts")

        part_numbers = {part["p"] for part in parts}
        expected_parts = set(range(1, total_parts + 1))
        if part_numbers != expected_parts:
            missing = sorted(expected_parts - part_numbers)
            raise ValueError(f"Missing parts: {missing}")
        if len(parts) != total_parts:
            raise ValueError("Some parts were given more than once")

        parts.sort(key=lambda part: part["p"])
        compressed = b"".join(part["d"] for part in parts)

        logger.info(f"Assembled {total_parts} part(s)")

        return cls._decompress(compressed)

    @staticmethod
    def _decompress(compressed: bytes) -> bytes:
        """Decompresses exactly one complete xz stream, within the size and memory limits."""
        try:
            decompressor = lzma.LZMADecompressor(
                format=lzma.FORMAT_XZ, memlimit=LZMA_MEMORY_LIMIT
            )
            # One byte more than allowed, to tell "exactly at the limit" from "too large".
            data = decompressor.decompress(compressed, max_length=MAX_ARCHIVE_SIZE + 1)
        except lzma.LZMAError as e:
            raise DecryptionError(DECOMPRESSION_ERROR) from e

        if len(data) > MAX_ARCHIVE_SIZE:
            raise DecryptionError(
                f"Decompressed content is larger than the maximum of {MAX_ARCHIVE_SIZE} bytes"
            )
        if not decompressor.eof or decompressor.unused_data:
            raise DecryptionError(DECOMPRESSION_ERROR)
        return data

    @staticmethod
    def extract_tar(tar_bytes: bytes, output_dir: str | Path) -> list[Path]:
        """
        Safely extracts a tar archive into output_dir.

        Returns:
            List of extracted file paths (directories are created but not listed).
        """
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        extracted = []
        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r") as tar:
            members = tar.getmembers()
            # Sandboxes extraction against path traversal, device files, etc.
            tar.extractall(output_dir, filter="data")

            for member in members:
                if member.isfile():
                    extracted.append(output_dir / member.name)

        logger.info(f"Extracted {len(extracted)} file(s) to {output_dir}")
        return extracted


if __name__ == "__main__":
    import os
    import random
    import shutil
    import tempfile

    logging.basicConfig(level=logging.DEBUG)
    logger.info("Test MultiPartQrProcessor")

    password = "test123"
    workdir = Path(tempfile.mkdtemp())
    try:
        # Single small file -> should fit in one QR code
        small_file = workdir / "small.txt"
        small_file.write_text("hello world")

        qr_strings = MultiPartQrProcessor.serialize_paths(
            [str(small_file)], password, max_qr_bytes=2953
        )
        assert len(qr_strings) == 1, f"expected 1 part, got {len(qr_strings)}"
        assert all(MultiPartQrProcessor.is_valid_qr_part(q) for q in qr_strings)

        out_dir = workdir / "out_single"
        tar_bytes = MultiPartQrProcessor.deserialize_to_bytes(qr_strings, password)
        extracted = MultiPartQrProcessor.extract_tar(tar_bytes, out_dir)
        assert len(extracted) == 1
        assert extracted[0].read_text() == "hello world"
        logger.info("Single small file: OK")

        # Large file -> multi-part, shuffled reassembly.
        # Kept deliberately small: every part runs its own full Argon2i
        # derivation (~0.3s each), so a part count in the single digits is
        # plenty to exercise the multi-part path without a slow self-test.
        large_file = workdir / "large.bin"
        large_file.write_bytes(os.urandom(2_500))

        qr_strings = MultiPartQrProcessor.serialize_paths(
            [str(large_file)], password, max_qr_bytes=800
        )
        assert len(qr_strings) > 1, "expected multiple parts for a large file"

        shuffled = qr_strings.copy()
        random.shuffle(shuffled)

        out_dir = workdir / "out_large"
        tar_bytes = MultiPartQrProcessor.deserialize_to_bytes(shuffled, password)
        extracted = MultiPartQrProcessor.extract_tar(tar_bytes, out_dir)
        assert len(extracted) == 1
        assert large_file.read_bytes() == extracted[0].read_bytes()
        logger.info(f"Large file ({len(qr_strings)} parts, shuffled): OK")

        # Multiple files at once
        file_a = workdir / "a.txt"
        file_b = workdir / "b.txt"
        file_a.write_text("file a")
        file_b.write_text("file b")

        qr_strings = MultiPartQrProcessor.serialize_paths(
            [str(file_a), str(file_b)], password, max_qr_bytes=2953
        )
        out_dir = workdir / "out_multi"
        tar_bytes = MultiPartQrProcessor.deserialize_to_bytes(qr_strings, password)
        extracted = MultiPartQrProcessor.extract_tar(tar_bytes, out_dir)
        assert {p.name for p in extracted} == {"a.txt", "b.txt"}
        logger.info("Multiple files: OK")

        # A whole folder (nested structure)
        folder = workdir / "myfolder"
        (folder / "subdir").mkdir(parents=True)
        (folder / "root.txt").write_text("root file")
        (folder / "subdir" / "nested.txt").write_text("nested file")

        qr_strings = MultiPartQrProcessor.serialize_paths(
            [str(folder)], password, max_qr_bytes=2953
        )
        out_dir = workdir / "out_folder"
        tar_bytes = MultiPartQrProcessor.deserialize_to_bytes(qr_strings, password)
        extracted = MultiPartQrProcessor.extract_tar(tar_bytes, out_dir)
        extracted_relnames = {p.relative_to(out_dir) for p in extracted}
        assert extracted_relnames == {
            Path("myfolder/root.txt"),
            Path("myfolder/subdir/nested.txt"),
        }
        logger.info("Whole folder (nested): OK")

        # Missing parts should raise a clear error
        qr_strings = MultiPartQrProcessor.serialize_paths(
            [str(large_file)], password, max_qr_bytes=800
        )
        try:
            MultiPartQrProcessor.deserialize_to_bytes(qr_strings[:-1], password)
            raise AssertionError("expected ValueError for missing parts")
        except ValueError as e:
            assert "Missing parts" in str(e)
        logger.info("Missing-parts detection: OK")

        # Wrong password should raise DecryptionError
        try:
            MultiPartQrProcessor.deserialize_to_bytes(qr_strings, "wrong password")
            raise AssertionError("expected DecryptionError for wrong password")
        except DecryptionError:
            pass
        logger.info("Wrong-password detection: OK")

        logger.info("All MultiPartQrProcessor self-tests passed!")
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
