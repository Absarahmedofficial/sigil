"""PyArmor runtime AES-key extractor.

This is a **port** of lil_house's
``tools/lil_house_v0.4.0/oneshot/runtime.py`` to a
pure-Python module with tests. The original is MIT-licensed
(Lil-House/Pyarmor-Static-Unpack-1shot), attributed in
``tools/README.md`` and the NOTICE in ``pyproject.toml``.

The mechanism
=============

A PyArmor 9.x runtime lives in a ``pyarmor_runtime_NNNNNN/``
directory next to the protected ``.pyc``. The directory has:

- ``__init__.py`` / ``__init__.pyc`` — sets up
  ``__pyarmor__`` on the package
- ``pyarmor_runtime.pyd`` (Windows) /
  ``pyarmor_runtime.so`` (Linux) /
  ``pyarmor_runtime.dylib`` (macOS) — the C extension
  that contains the actual decryption logic

The C extension embeds a 270-byte RSA certificate
(``GLOBAL_CERT`` below) and three other data parts at fixed
offsets in the binary. The AES-128 key that decrypts the
protected .pyc body is:

    md5(part_1 || part_2 || part_3 || GLOBAL_CERT)

This key is **the same for every .pyc that uses this
runtime** (i.e. for every .pyc in the same protected
package). Once we have the key, we can decrypt the .pyc
body offline, without ever calling ``__pyarmor__`` — and
therefore without triggering PyArmor's anti-tamper check.

Usage::

    from pyglimmer_toolkit.core._pyarmor_runtime_key import (
        RuntimeKey,
        extract_key_from_pyd,
    )
    info = extract_key_from_pyd("path/to/pyarmor_runtime.pyd")
    print(info.aes_key.hex(), info.serial_number, info.product)

Or directly::

    info = RuntimeKey.from_pyd_bytes(open("pyd", "rb").read())
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from typing import Optional


# The 270-byte RSA certificate embedded in every PyArmor 9.x
# runtime. From lil_house's runtime.py lines 7-25. The key
# derivation depends on this exact byte sequence; changing
# it produces a different AES key (and therefore wrong
# decryption).
GLOBAL_CERT: bytes = bytes.fromhex(
    "30 82 01 0a 02 82 01 01 00 bf 65 30 f3 bd 67 e7"
    " a6 9d f8 db 18 b2 b9 c1 c0 5f fe fb e5 4b 91 df"
    " 6f 38 da 51 cc ea c4 d3 04 bd 95 27 86 c1 13 ca"
    " 73 15 44 4d 97 f5 10 b9 52 21 72 16 c8 b2 84 5f"
    " 45 56 32 e7 c2 6b ad 2b d9 df 52 d6 e9 d1 2a ba"
    " 35 e4 43 ab 54 e7 91 c5 ce d1 f1 ba a5 9f f4 ca"
    " db 89 04 3d f8 9f 6a 8b 8a 29 39 f8 4c 0d b8 a0"
    " 6d 51 c4 74 24 64 fe 1a 23 97 f3 61 ea de c8 97"
    " dc 57 60 34 be 2c 18 50 3b d1 76 3b 49 2a 39 9a"
    " 37 18 53 8f 1d 4c 82 b1 a0 33 43 57 19 ad 67 e7"
    " af 09 fb 04 54 a9 ea c0 c1 e9 32 6c 77 92 7f 9f"
    " 7c 08 7c e8 a1 5d a4 fc 40 e6 6e 18 db bf 45 53"
    " 4b 5c a7 9d f2 8f 7e 6c 04 b0 4d ee 99 25 9a 87"
    " 84 6e 9e fe 3c 72 ec b0 64 dd 2e db ad 32 fa 1d"
    " 4b 2c 1a 78 85 7c bc 2c d0 d7 83 77 5f 92 d5 db"
    " 59 10 96 53 2e 5d c7 42 12 b8 61 cb 2c 5f 46 14"
    " 9e 93 b0 53 21 a2 74 34 2d 02 03 01 00 01"
)


# Sentinel for the trial version (all zeros serial).
_TRIAL_SERIAL = "000000"


# Default RuntimeKey for the trial build (serial 000000).
# From lil_house's RuntimeInfo.default() classmethod.
_TRIAL_PART_2: bytes = bytes.fromhex(
    "30 81 89 02 81 81 00 A8 ED 64 F4 83 49 13 FC 0F"
    " 86 6F 00 5A 8F E4 91 AA ED 1C EA D4 BB 4C 3F 7C"
    " 24 21 01 A8 D0 7D 93 F4 BF E7 FB 8C 06 57 88 6A"
    " 2E 9B 54 53 D5 7B 8F F6 83 DF 72 00 42 A3 2D 18"
    " 30 AD 3A E4 F1 E4 3A 3C 8C EA F5 46 F3 BB 75 62"
    " 11 84 FB 3F 3B 4C 35 61 4E 46 A1 E0 9E 3C B6 7A"
    " BA 52 C5 B6 40 F6 AD AB BC D5 CF 5B 40 CB 8D 13"
    " C4 28 B8 90 93 C4 76 01 09 8E 05 1E 61 FA 90 4C"
    " BF 67 D4 A7 D5 82 C1 02 03 01 00 01"
)
_TRIAL_PART_3: bytes = bytes.fromhex(
    "69 2E 6E 6F 6E 2D 70 72 6F 66 69 74 73 E7 5A 41"
    " 9B DC 77 53 CA 1D E7 04 EB EF DA C9 A3 6C 0F 7B"
    " 00 00 00 01 00 00 00 00 00 00 00 00 00 00 00 00"
    " 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00"
    " 00 00 00 00 00 00 00 00 00 00 00"
)
_TRIAL_PART_1: bytes = b"pyarmor-vax-000000\x00\x00"


@dataclass(frozen=True)
class RuntimeKey:
    """AES key + metadata for a single PyArmor 9.x runtime.

    Attributes:
        file_path: Path to the .pyd/.so/.dylib (or "<bytes>"
            for in-memory, or "<default>" for the trial build).
        part_1: 20 bytes from offset 0x2C of the .pyd. Starts
            with ``b"pyarmor-vax-"`` + 6-byte serial + 2 pad.
        part_2: ASN.1 certificate, variable length. Read from
            a 4-byte-length-prefixed offset stored at 0x50.
        part_3: Mix-string AES nonce + product name. Read from
            a length-prefixed offset stored at 0x58.
        serial_number: 6-character ASCII serial (e.g. "011887").
            "000000" indicates the trial build.
        aes_key: 16-byte AES-128 key.
        mix_str_nonce: 12-byte nonce for AES-CTR decryption of
            mix-string-encrypted string constants.
        product: Human-readable product name (e.g. "hearhour"),
            extracted from part_3.
    """
    file_path: str
    part_1: bytes
    part_2: bytes
    part_3: bytes
    serial_number: str
    aes_key: bytes
    mix_str_nonce: bytes
    product: str

    def is_trial(self) -> bool:
        """True if this is the trial build (serial 000000)."""
        return self.serial_number == _TRIAL_SERIAL

    def __str__(self) -> str:
        return (
            f"========================\n"
            f"Pyarmor Runtime "
            f"({'Trial' if self.is_trial() else self.serial_number}) "
            f"Information:\n"
            f"Product: {self.product}\n"
            f"AES key: {self.aes_key.hex()}\n"
            f"Mix string AES nonce: {self.mix_str_nonce.hex()}\n"
            f"========================"
        )

    @classmethod
    def default(cls) -> "RuntimeKey":
        """The trial build's RuntimeKey (serial 000000)."""
        part_1 = _TRIAL_PART_1
        part_2 = _TRIAL_PART_2
        part_3 = _TRIAL_PART_3
        aes_key = hashlib.md5(
            part_1 + part_2 + part_3 + GLOBAL_CERT
        ).digest()
        # Product from part_3[2:]: skip first 2 bytes, take
        # until first non-printable.
        product = ""
        for c in part_3[2:]:
            if 32 <= c <= 126:
                product += chr(c)
            else:
                break
        return cls(
            file_path="<default>",
            part_1=part_1,
            part_2=part_2,
            part_3=part_3,
            serial_number=_TRIAL_SERIAL,
            aes_key=aes_key,
            mix_str_nonce=part_3[:12],
            product=product,
        )

    @classmethod
    def from_pyd_bytes(cls, data: bytes, file_path: str = "<bytes>") -> "RuntimeKey":
        """Build a RuntimeKey from raw .pyd/.so bytes.

        This is the in-memory equivalent of
        :func:`extract_key_from_pyd`. Useful for tests and
        for embedded runtimes.

        :param data: The full .pyd/.so/.dylib contents.
        :param file_path: A label for error messages and
            ``__str__`` output.
        :return: The extracted :class:`RuntimeKey`.
        :raises ValueError: if ``data`` is not a PyArmor
            runtime (no ``b"pyarmor-vax"`` magic) or if
            it appears to be a runtime template.
        """
        cur = data.find(b"pyarmor-vax")
        if cur == -1:
            # UPX-packed detection: lil_house warns but
            # we raise. UPX-packed runtimes need to be
            # unpacked first.
            if data.find(b"UPX!") != -1 and data.find(b"UPX0") != -1:
                raise ValueError(
                    f"{file_path}: runtime appears to be UPX-packed; "
                    f"unpack with `upx -d` first"
                )
            raise ValueError(
                f"{file_path}: not a PyArmor 9.x runtime "
                f"(no 'pyarmor-vax' magic)"
            )
        if data[cur + 11:cur + 18] == b"\x00" * 7:
            # Runtime template: lil_house skips these silently
            # because they don't contain a real key.
            raise ValueError(
                f"{file_path}: this is a runtime template, "
                f"no AES key embedded"
            )
        # Align with the .pyd file format. lil_house's
        # extract_info_win64() assumes b"pyarmor-vax" lives
        # at offset 0x???2C in .pyd files, so we shift back
        # 0x2C bytes from `cur` to get the start of the .pyd
        # header. For .so/.dylib the offset is different and
        # this will give wrong results — same as lil_house's
        # known bug (see research/PYARMOR_BUGS.md Bug 1).
        aligned = bytearray(data[max(0, cur - 0x2C):cur - 0x2C + 1024 * 1024])

        # Check for external key file (.pyarmor.ikey).
        if aligned[0x5C] & 1 != 0:
            raise NotImplementedError(
                f"{file_path}: external key file '.pyarmor.ikey' "
                f"is not supported by this extractor"
            )

        # Optional XOR MUT region (some PyArmor builds).
        if _read_dword(aligned, 0x4C) != 0:
            xor_flag = 0x60 + _read_dword(aligned, 0x48)
            xor_target = 0x60 + _read_dword(aligned, 0x50)
            xor_length = int.from_bytes(
                aligned[xor_flag + 1:xor_flag + 4], "little"
            )
            if aligned[xor_flag] == 1:
                for i in range(xor_length):
                    aligned[xor_target + i] ^= aligned[xor_flag + 4 + i]

        # Extract the three parts.
        part_1 = bytes(aligned[0x2C:0x2C + 20])
        part_2_offset = _read_dword(aligned, 0x50)
        part_2_len = _read_dword(aligned, 0x54)
        part_2 = bytes(aligned[0x60 + part_2_offset:0x60 + part_2_offset + part_2_len])

        var_a1 = 0x60 + _read_dword(aligned, 0x58)
        part_3_len = _read_dword(aligned, var_a1 + 4)
        part_3 = bytes(aligned[var_a1 + 0x20:var_a1 + 0x20 + part_3_len])

        # Serial number is bytes [12:18] of part_1 decoded
        # as UTF-8 (in practice ASCII).
        serial = part_1[12:18].decode("utf-8", errors="replace")
        aes_key = hashlib.md5(
            part_1 + part_2 + part_3 + GLOBAL_CERT
        ).digest()
        mix_nonce = part_3[:12]

        # Product name: start at part_3[2] (skip 2 padding
        # bytes), take until first non-printable ASCII.
        product = ""
        for c in part_3[2:]:
            if 32 <= c <= 126:
                product += chr(c)
            else:
                break

        return cls(
            file_path=file_path,
            part_1=part_1,
            part_2=part_2,
            part_3=part_3,
            serial_number=serial,
            aes_key=aes_key,
            mix_str_nonce=mix_nonce,
            product=product,
        )


def _read_dword(data, offset: int) -> int:
    """Little-endian 4-byte unsigned int at ``data[offset]``."""
    return int.from_bytes(data[offset:offset + 4], "little")


def extract_key_from_pyd(pyd_path: str) -> RuntimeKey:
    """Read a .pyd file from disk and extract its AES key.

    :param pyd_path: Filesystem path to the .pyd.
    :return: The extracted :class:`RuntimeKey`.
    :raises FileNotFoundError: if the file doesn't exist.
    :raises ValueError: if the file isn't a PyArmor runtime.
    """
    with open(pyd_path, "rb") as f:
        data = f.read()
    return RuntimeKey.from_pyd_bytes(data, file_path=pyd_path)
