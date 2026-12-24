# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

import gc

import nacl.pwhash
import pytest

from app.crypt_utils import CryptoUtils


@pytest.fixture(scope="session", autouse=True)
def fast_argon2i():
    """
    Uses libsodium's minimum Argon2i cost parameters for the whole test session.

    Production code uses far more expensive params, and every part in the current
    format runs its own full Argon2i derivation -- leaving those on would
    make a multi-part test suite take minutes instead of seconds for no benefit,
    since the KDF logic being tested is identical either way.
    """
    original_ops = CryptoUtils.DEFAULT_OPSLIMIT
    original_mem = CryptoUtils.DEFAULT_MEMLIMIT
    CryptoUtils.DEFAULT_OPSLIMIT = nacl.pwhash.argon2i.OPSLIMIT_MIN
    CryptoUtils.DEFAULT_MEMLIMIT = nacl.pwhash.argon2i.MEMLIMIT_MIN
    yield original_ops, original_mem
    CryptoUtils.DEFAULT_OPSLIMIT = original_ops
    CryptoUtils.DEFAULT_MEMLIMIT = original_mem


@pytest.fixture(autouse=True)
def collect_tk_garbage():
    """
    Frees Tk objects of earlier tests on the main thread.

    Otherwise the garbage collector may run in a worker thread of a later test, where
    tkinter's Variable.__del__ blocks until it fails with "main thread is not in main loop".
    """
    gc.collect()


@pytest.fixture
def password():
    return "test-password123"
