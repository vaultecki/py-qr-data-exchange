# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

import base64
import io
import logging
import lzma
import math
import os
import re
import tarfile
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

import msgpack
import nacl.secret

from app import crypt_utils

logger = logging.getLogger(__name__)

# Aggressive preset for best compression ratio (this is done once per generation, not per part).
LZMA_PRESET = 9 | lzma.PRESET_EXTREME

FORMAT_VERSION = 1
# Every QR code text starts with these characters: they encode a msgpack map with two
# entries, the key "s" and the header of the salt. Must be adapted if that layout changes.
QR_TEXT_START = re.compile("(?=gqFzxB)")

# Capacity of the largest possible QR code (version 40, error correction L, byte mode).
MAX_QR_TEXT_LENGTH = 2953
# Every part costs a full Argon2i run, so this is already close to an hour of key derivation.
MAX_TOTAL_PARTS = 10_000
# From this many parts on, the user is warned before the key derivation starts.
MANY_PARTS = 50
SECONDS_PER_PART = 0.3  # rough estimate for a typical PC
# LZMA can expand a single QR code to more than 10 MB, so a handful could fill up the memory.
MAX_ARCHIVE_SIZE = 256 * 1024 * 1024
# Decoding our own preset needs about 65 MB; the stream itself could demand up to 4 GB.
LZMA_MEMORY_LIMIT = 128 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 100_000
MAX_MEMBER_NAME_LENGTH = 4096

DECOMPRESSION_ERROR = (
    "Decompression failed. Parts may be corrupted or come from different encryption runs."
)


class DecryptionError(Exception):
    """Raised when a part cannot be decrypted (wrong password or corrupted data)."""
    pass


class GenerationCancelled(Exception):
    """Raised when the user decided against generating a large number of QR codes."""
    pass


class ArchiveError(ValueError):
    """Raised when the tar archive is malformed or contains something unsafe."""
    pass


class _LimitedBuffer(io.BytesIO):
    """
    Refuses to grow beyond MAX_ARCHIVE_SIZE.

    Checking the file sizes beforehand is not enough: tar headers take up space as well,
    and files can grow in the meantime.
    """

    def write(self, data) -> int:
        if self.tell() + len(data) > MAX_ARCHIVE_SIZE:
            raise ValueError(
                f"Content is too large: the archive exceeds the maximum of {MAX_ARCHIVE_SIZE} bytes"
            )
        return super().write(data)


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

    @classmethod
    def _build_tar(cls, paths: Sequence[str]) -> bytes:
        """Bundles the given files/directories into an in-memory tar archive."""
        # Selecting the very same path twice is harmless, so it's just added once.
        unique_paths = {Path(path).absolute(): Path(path) for path in paths}.values()
        cls._check_input(unique_paths)

        buffer = _LimitedBuffer()
        # dereference stores hard links as regular files, since links are refused when reading.
        with tarfile.open(fileobj=buffer, mode="w", dereference=True) as tar:
            for p in unique_paths:
                tar.add(str(p), arcname=p.name)
        tar_bytes = buffer.getvalue()

        # Refuse now what would be refused when reading, instead of after the QR codes are printed.
        with cls._open_tar(tar_bytes) as tar:
            members = cls._checked_members(tar, tar_bytes)

        # Only checked here and not when reading, since past releases generated such archives.
        names = Counter(member.name for member in members if member.isreg())
        duplicates = [name for name, count in names.items() if count > 1]
        if duplicates:
            raise ValueError(
                "Several selected files have the same name and would overwrite each other: "
                + ", ".join(duplicates[:5])
                + (f" and {len(duplicates) - 5} more" if len(duplicates) > 5 else "")
            )
        return tar_bytes

    @staticmethod
    def _check_entry_count(count: int) -> None:
        if count > MAX_ARCHIVE_MEMBERS:
            raise ValueError(
                f"Content is too large: more than {MAX_ARCHIVE_MEMBERS} files and folders"
            )

    @classmethod
    def _check_input(cls, paths: Iterable[Path]) -> None:
        """
        Refuses unsuitable input before any file content is read into memory.

        Symlinks inside a folder are refused, because following them could silently
        include files from anywhere. A link that was selected itself is followed.
        """
        total_size = 0
        total_entries = 0
        for selected in paths:
            files = [selected]
            total_entries += 1
            cls._check_entry_count(total_entries)
            if selected.is_dir():
                files = []
                for root, dirs, names in os.walk(selected):
                    # Even empty files take up space in the archive.
                    total_entries += len(dirs) + len(names)
                    cls._check_entry_count(total_entries)
                    for name in dirs + names:
                        path = Path(root, name)
                        if path.is_symlink():
                            raise ValueError(f"Folder contains a symbolic link: {path}")
                    files += [Path(root, name) for name in names]

            for file in files:
                total_size += file.stat().st_size
                if total_size > MAX_ARCHIVE_SIZE:
                    raise ValueError(
                        f"Content is too large: more than the maximum of {MAX_ARCHIVE_SIZE} bytes"
                    )

    @staticmethod
    def _max_chunk_size(max_qr_bytes: int) -> int:
        """Computes how many compressed bytes fit into the 'd' field of a single QR code."""
        # base64 encodes 3 bytes as 4 characters and pads incomplete groups.
        capacity = min(max_qr_bytes, MAX_QR_TEXT_LENGTH) // 4 * 3

        # Everything around the chunk has a fixed size, apart from a few header bytes that
        # depend on the values. Measuring with the largest possible ones is always enough.
        chunk = bytes(max(capacity, 0))
        inner = msgpack.packb(
            {"v": FORMAT_VERSION, "p": MAX_TOTAL_PARTS, "t": MAX_TOTAL_PARTS, "d": chunk}
        )
        encrypted = bytes(
            nacl.secret.SecretBox.NONCE_SIZE + len(inner) + nacl.secret.SecretBox.MACBYTES
        )
        outer = msgpack.packb({"s": crypt_utils.CryptoUtils.generate_salt(), "e": encrypted})

        max_chunk = capacity - (len(outer) - len(chunk))
        if max_chunk <= 0:
            raise ValueError(f"max_qr_bytes={max_qr_bytes} is too small to fit any data")
        return max_chunk

    @classmethod
    def serialize_paths(
        cls,
        paths: Sequence[str],
        password: str,
        max_qr_bytes: int,
        confirm_many_parts: Callable[[int], bool] | None = None,
    ) -> list[str]:
        """
        Packs the given files/directories into one or more QR code strings.

        Args:
            paths: Files and/or directories to bundle.
            password: Password for encryption.
            max_qr_bytes: Maximum size (base64 chars) per QR code, at most MAX_QR_TEXT_LENGTH.
            confirm_many_parts: Called with the number of parts if there are at least
                MANY_PARTS, before the slow key derivation. Returning False cancels.

        Returns:
            List of QR code strings (length 1 if everything fits in one QR code).
        """
        if not paths:
            raise ValueError("No input paths provided")

        tar_bytes = cls._build_tar(paths)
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

        if (
            total_parts >= MANY_PARTS
            and confirm_many_parts is not None
            and not confirm_many_parts(total_parts)
        ):
            raise GenerationCancelled("Cancelled")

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
    def describe_many_parts(total_parts: int) -> str:
        minutes = total_parts * SECONDS_PER_PART / 60
        duration = "less than a minute" if minutes < 1 else f"about {minutes:.0f} minute(s)"
        return (
            f"This needs {total_parts} QR codes. Generating them takes {duration}, "
            f"and all of them are needed to restore the files."
        )

    @staticmethod
    def split_texts(text: str) -> list[str]:
        """Splits several QR code texts that were joined with or without whitespace."""
        return [part for part in QR_TEXT_START.split("".join(text.split())) if part]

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
        return base64.b64decode(text, validate=True)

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
    def _open_tar(tar_bytes: bytes) -> tarfile.TarFile:
        try:
            # "r:" instead of "r": the latter would also transparently decompress
            # gzip/bz2/xz data, bypassing the size limit.
            return tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:")
        except tarfile.TarError as e:
            raise ArchiveError(f"Invalid archive: {e}") from e

    @classmethod
    def _checked_members(cls, tar: tarfile.TarFile, tar_bytes: bytes) -> list[tarfile.TarInfo]:
        """Reads all members of the archive, refusing it as a whole if any of them is invalid."""
        members: list[tarfile.TarInfo] = []
        end = 0
        try:
            for member in tar:
                if len(members) >= MAX_ARCHIVE_MEMBERS:
                    raise ArchiveError(
                        f"Archive contains more than {MAX_ARCHIVE_MEMBERS} files and folders"
                    )
                cls._check_member(member)
                members.append(member)
                size = member.size if member.isreg() else 0
                end = member.offset_data + math.ceil(size / tarfile.BLOCKSIZE) * tarfile.BLOCKSIZE
        except ArchiveError:
            raise
        except (tarfile.TarError, ValueError, OverflowError, RecursionError) as e:
            raise ArchiveError(f"Invalid archive: {e}") from e

        # tarfile silently stops at a damaged header, which would drop the remaining files.
        if end > len(tar_bytes) or tar_bytes.count(0, end) != len(tar_bytes) - end:
            raise ArchiveError("Invalid archive: damaged or truncated")

        # The same file may legitimately occur twice (the last one wins), but a path
        # can't be a file and a folder at once.
        files = {PurePosixPath(member.name) for member in members if member.isreg()}
        for member in members:
            path = PurePosixPath(member.name)
            if (member.isdir() and path in files) or not files.isdisjoint(path.parents):
                raise ArchiveError(f"Archive uses a file as a folder: {member.name!r}")
        return members

    @staticmethod
    def _is_safe_name(name: str, path_type: type[PurePath] = PurePath) -> bool:
        """
        Whether a name stays inside the output folder, by the rules of the current system:
        a backslash or colon is harmless on Linux, but not on Windows.
        """
        path = path_type(name)
        if path.anchor or ".." in path.parts or "\0" in name:
            return False
        # On Windows, "file.txt:stream" would write to a hidden alternate data stream.
        return not (isinstance(path, PureWindowsPath) and ":" in name)

    @classmethod
    def _check_member(cls, member: tarfile.TarInfo) -> None:
        name = member.name
        if len(name) > MAX_MEMBER_NAME_LENGTH:
            raise ArchiveError(f"Name in archive is too long: {name[:50]!r}...")
        if not cls._is_safe_name(name):
            raise ArchiveError(f"Unsafe path in archive: {name!r}")
        if member.size < 0:
            raise ArchiveError(f"Invalid size in archive: {name!r}")
        if member.isdir() and member.size != 0:
            raise ArchiveError(f"Folder in archive has unexpected data: {name!r}")
        if member.issym() or member.islnk():
            raise ArchiveError(f"Archive contains a link: {name!r}")
        is_regular = member.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and not member.issparse()
        if not (is_regular or member.isdir()):
            raise ArchiveError(f"Archive contains something other than files and folders: {name!r}")

    @classmethod
    def extract_tar(cls, tar_bytes: bytes, output_dir: str | Path) -> list[Path]:
        """
        Safely extracts a tar archive into output_dir.

        Returns:
            List of extracted file paths (directories are created but not listed).
        """
        output_dir = Path(output_dir)
        extracted = []
        with cls._open_tar(tar_bytes) as tar:
            # Everything is checked before the first write, so a refused archive leaves no traces.
            members = cls._checked_members(tar, tar_bytes)
            for member in members:
                # The names are already known to be safe. This also covers symlinks that
                # exist in the output folder and lead out of it.
                try:
                    tarfile.data_filter(member, str(output_dir))
                except tarfile.FilterError as e:
                    raise ArchiveError(f"Unsafe path in archive: {e}") from e

            output_dir.mkdir(parents=True, exist_ok=True)
            tar.extractall(output_dir, members=members, filter="data")

            for member in members:
                if member.isfile():
                    extracted.append(output_dir / member.name)

        logger.info(f"Extracted {len(extracted)} file(s) to {output_dir}")
        return extracted


if __name__ == "__main__":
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
