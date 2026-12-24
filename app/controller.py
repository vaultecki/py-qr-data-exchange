# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from PIL import Image
from qrcode import constants

from app import service
from app.qr_multi_part import DecryptionError

logger = logging.getLogger(__name__)


class QrExchangeController:
    """
    Mediates between GUI and business logic.
    GUI calls controller methods and receives callbacks for success/errors.
    """

    def __init__(self, max_qr_bytes: int = 2953):
        self.max_qr_bytes = max_qr_bytes

    def generate_qr_async(self, paths: list[str], password: str,
                          on_success: Callable[[list[Image.Image], list[str]], None],
                          on_error: Callable[[Exception], None],
                          confirm_many_parts: Callable[[int], bool] | None = None,
                          for_print: bool = False):
        """
        Starts a worker thread that packs the given files/directories and generates QR code(s).

        on_success receives (images, texts) -- always lists.
        confirm_many_parts is called on the worker thread, which waits for its result.
        With for_print, the QR codes are coarser and tolerate more damage.
        """

        max_bytes = service.PRINT_DEFAULT_BYTES if for_print else self.max_qr_bytes
        error_correction = (
            service.PRINT_ERROR_CORRECTION if for_print else constants.ERROR_CORRECT_L
        )

        def worker():
            try:
                images, texts = service.generate_qr_from_paths(
                    paths, password, max_bytes, confirm_many_parts, error_correction
                )
                logger.info(f"QR generation complete. {len(images)} QR code(s)")
                on_success(images, texts)
            except Exception as e:
                logger.error(f"QR generation error: {e}")
                on_error(e)

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def decrypt_qr_data(qr_texts: list[str], password: str, output_dir: str) -> list[Path]:
        """
        Pure business logic: no thread needed, called from UI thread.

        Decrypts and extracts the recovered files/folders into output_dir.

        Returns:
            List of extracted file paths.
        """
        try:
            return service.decrypt_qr_data(qr_texts, password, output_dir)
        except DecryptionError as e:
            raise e
        except Exception as e:
            raise Exception(f"Unexpected error during decryption: {e}") from e

    @staticmethod
    def is_valid_qr_part(qr_text: str) -> bool:
        """Structural check only: does this look like one of our QR codes?"""
        return service.is_valid_qr_part(qr_text)

    @staticmethod
    def get_part_info(qr_text: str, password: str) -> tuple[int, int]:
        """
        Decrypts a single QR part just enough to learn its part number and
        total-part count. Requires the correct password (this info is encrypted).
        """
        try:
            return service.get_part_info(qr_text, password)
        except DecryptionError as e:
            raise e
        except Exception as e:
            raise Exception(f"Unexpected error while reading part info: {e}") from e
