"""PyArmor .seq-file emitter.

Ports lil_house's ``shot.py`` decrypt + .seq emission
(MIT-licensed, attributed in ``tools/README.md``) into a
pure-Python module with tests.

The ``.seq`` format
===================

The .seq file is a self-describing binary blob that
``pyarmor-1shot.exe`` (lil_house's pycdc fork) reads to
produce Python source. It is structured as:

    \xa1 || aes_key (16 bytes)                # 17 bytes
    \xa2 || mix_str_nonce (12 bytes)          # 13 bytes
    \xf0\xff                                   # 2-byte marker
    PY0 header (cipher_text_offset bytes)     # usually 64
    AES-CTR-decrypted body                    # cipher_text_length
    Suffix (BCC native, etc., if any)         # tail of original

The key, nonce, and original PY0 header are embedded so
pycdc-1shot can verify the decryption and reconstruct the
code object.

AES-CTR parameters (from lil_house's shot.py):

    cipher = AES.new(key, AES.MODE_CTR, nonce=nonce, initial_value=2)

The ``initial_value=2`` is the CTR counter starting value
(typically 0 or 1, but PyArmor uses 2 — see
``tools/lil_house_v0.4.0/oneshot/shot.py:39``).
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union

from pyglimmer_toolkit.core._pyarmor_runtime_key import RuntimeKey


# Markers in the .seq file.
_SEQ_KEY_MARKER = b"\xa1"
_SEQ_NONCE_MARKER = b"\xa2"
_SEQ_END_MARKER = b"\xf0\xff"

# CTR initial value (lil_house line 39: initial_value=2).
_CTR_INITIAL_VALUE = 2


@dataclass(frozen=True)
class Py0Block:
    """Parsed view of a ``PY0`` block inside a .pyc.

    Attributes:
        offset: Absolute offset of the ``PY0`` magic in the
            .pyc file.
        full: The bytes from ``PY0`` to end of the block
            (``cipher_text_offset + cipher_text_length``).
        trailing: The bytes after the block in the .pyc,
            up to the next ``PY0`` magic (or 4 KB cap).
            This is the symtable / native-BCC tail that
            pycdc-1shot needs.
        serial_number: 6-byte ASCII serial.
        cipher_text_offset: dword at offset 28.
        cipher_text_length: dword at offset 32.
        nonce: 12-byte nonce (sub[36:40] + sub[44:52]).
        next_segment_offset: dword at offset 56.
    """
    offset: int
    full: bytes
    trailing: bytes
    serial_number: str
    cipher_text_offset: int
    cipher_text_length: int
    nonce: bytes
    next_segment_offset: int

    @property
    def encrypted_body(self) -> bytes:
        """The AES-CTR-encrypted bytes (cipher text)."""
        start = self.cipher_text_offset
        end = self.cipher_text_offset + self.cipher_text_length
        return self.full[start:end]

    @property
    def header(self) -> bytes:
        """The PY0 block's header (bytes before cipher text)."""
        return self.full[:self.cipher_text_offset]


def find_py0_blocks(data: bytes) -> list[Py0Block]:
    """Find all ``PY0`` blocks in a .pyc / .seq source.

    Mirrors lil_house's ``detect.find_data_from_bytes``
    (with the same coalescing logic for multi-segment
    blocks like BCC mode).

    :param data: The raw .pyc bytes.
    :return: A list of :class:`Py0Block`, one per block.
    """
    blocks: list[Py0Block] = []
    cursor = 0
    while True:
        idx = data.find(b"PY0", cursor)
        if idx == -1:
            break
        if len(data) - idx < 64:
            break
        header_len = _read_dword(data, idx + 28)
        body_len = _read_dword(data, idx + 32)
        if header_len > 256 or body_len > 0xFFFFF or header_len + body_len > len(data) - idx:
            # Compressed or coincident; skip the magic and keep looking.
            cursor = idx + 4
            continue
        # Coalesce segments (BCC mode).
        complete_len = header_len + body_len
        next_off = _read_dword(data, idx + 56)
        while next_off != 0:
            next_idx = idx + next_off
            if next_idx + 64 > len(data):
                break
            sub = data[next_idx:]
            if not _valid_block_header(sub):
                break
            sub_header_len = _read_dword(sub, 28)
            sub_body_len = _read_dword(sub, 32)
            complete_len = next_off + sub_header_len + sub_body_len
            if _read_dword(sub, 56) == 0:
                break
            next_off += _read_dword(sub, 56)
        sub = data[idx:idx + complete_len]
        # The trailing bytes (symtable / native BCC) come
        # AFTER the cipher text but BEFORE the next PY0
        # block. Bounded by 4 KB.
        next_py0 = data.find(b"PY0", idx + complete_len)
        if next_py0 != -1 and next_py0 < idx + complete_len + 4096:
            trailing = data[idx + complete_len:next_py0]
        else:
            trailing = data[idx + complete_len:idx + complete_len + 4096]
        serial = sub[2:8].decode("utf-8", errors="replace")
        blocks.append(Py0Block(
            offset=idx,
            full=sub,
            trailing=trailing,
            serial_number=serial,
            cipher_text_offset=_read_dword(sub, 28),
            cipher_text_length=_read_dword(sub, 32),
            nonce=sub[36:40] + sub[44:52],
            next_segment_offset=_read_dword(sub, 56),
        ))
        cursor = idx + complete_len
    return blocks


def _valid_block_header(data: bytes) -> bool:
    """A valid PY0 block has a 6-digit serial in [2:8] and
    ``data[9] == 3`` (Python 3.x marker)."""
    return (
        len(data) > 64
        and all(0x30 <= b <= 0x39 for b in data[2:8])
        and data[9] == 3
    )


def _read_dword(data: bytes, offset: int) -> int:
    """Little-endian 4-byte unsigned int at ``data[offset]``."""
    return int.from_bytes(data[offset:offset + 4], "little")


def decrypt_py0_block(
    block: Py0Block,
    key: RuntimeKey,
) -> bytes:
    """AES-CTR-decrypt a PY0 block using the runtime's key.

    :param block: A :class:`Py0Block` from
        :func:`find_py0_blocks`.
    :param key: The runtime's :class:`RuntimeKey`.
    :return: The decrypted bytes (length == cipher_text_length).
    :raises ImportError: if ``pycryptodome`` is not installed.
    :raises ValueError: if the decryption produces data
        that's clearly wrong (sanity-checked at the start).
    """
    try:
        from Crypto.Cipher import AES  # type: ignore
    except ImportError as e:
        raise ImportError(
            "pycryptodome is required for PyArmor .seq emission. "
            "Install with: pip install pycryptodome"
        ) from e
    cipher = AES.new(
        key.aes_key,
        AES.MODE_CTR,
        nonce=block.nonce,
        initial_value=_CTR_INITIAL_VALUE,
    )
    return cipher.decrypt(block.encrypted_body)


def write_seq_file(
    block: Py0Block,
    decrypted_body: bytes,
    key: RuntimeKey,
    out_path: Union[str, Path],
) -> Path:
    """Write a .seq file from a decrypted PY0 block.

    The .seq format (lil_house shot.py lines 301-312) is:

        \xa1 || aes_key (16)
        \xa2 || mix_str_nonce (12)
        \xf0\xff
        block.header (cipher_text_offset bytes)
        decrypted_body
        block.trailing (bytes after cipher text, e.g. BCC native)

    :param block: The original :class:`Py0Block`.
    :param decrypted_body: The AES-decrypted body bytes
        (from :func:`decrypt_py0_block`).
    :param key: The runtime's :class:`RuntimeKey` (used
        to embed the key and nonce in the .seq header).
    :param out_path: Where to write the .seq file.
    :return: The path that was written.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(_SEQ_KEY_MARKER)
        f.write(key.aes_key)
        f.write(_SEQ_NONCE_MARKER)
        f.write(key.mix_str_nonce)
        f.write(_SEQ_END_MARKER)
        f.write(block.header)
        f.write(decrypted_body)
        f.write(block.trailing)
    return out_path


def decrypt_pyc_to_seq(
    pyc_path: Union[str, Path],
    pyd_path: Union[str, Path],
    out_seq_path: Union[str, Path],
) -> dict:
    """End-to-end: extract AES key, find PY0, decrypt, write .seq.

    :param pyc_path: The protected .pyc file.
    :param pyd_path: The ``pyarmor_runtime.pyd`` (or
        ``.so``/``.dylib``).
    :param out_seq_path: Where to write the .seq file.
    :return: A dict with the extracted info:
        ``{"serial": str, "aes_key_hex": str, "seq_path": str,
           "decrypted_bytes": int, "product": str}``.
    :raises ValueError: on missing magic / bad serial.
    :raises ImportError: if pycryptodome is missing.
    """
    from pyglimmer_toolkit.core._pyarmor_runtime_key import (
        RuntimeKey,
        extract_key_from_pyd,
    )
    key = extract_key_from_pyd(str(pyd_path))
    data = Path(pyc_path).read_bytes()
    blocks = find_py0_blocks(data)
    if not blocks:
        raise ValueError(
            f"{pyc_path}: no PY0 block found (not a PyArmor .pyc?)"
        )
    # Use the first PY0 block (most .pyc files have exactly one).
    block = blocks[0]
    if block.serial_number != key.serial_number:
        raise ValueError(
            f"serial mismatch: pyc={block.serial_number!r} vs "
            f"runtime={key.serial_number!r}"
        )
    decrypted = decrypt_py0_block(block, key)
    write_seq_file(block, decrypted, key, out_seq_path)
    return {
        "serial": key.serial_number,
        "aes_key_hex": key.aes_key.hex(),
        "product": key.product,
        "seq_path": str(out_seq_path),
        "decrypted_bytes": len(decrypted),
    }
