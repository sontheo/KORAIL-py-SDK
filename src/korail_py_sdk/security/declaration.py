"""Software declaration tokens; no enrollment or hardware attestation.

The wire format is documented in docs/PROVENANCE.md. The build constant below
is a public protocol parameter, not a user credential or device secret.
"""

from __future__ import annotations

import base64
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from typing import TYPE_CHECKING

from korail_py_sdk.models.records import DynapathRequestContext

_BUILD_CONSTANT = b"9a330fd663b62c5f888a7ce76ac7202d93f646b4e0bd605cd4183278ca4ca888"
_DIGITS = "TeFOuQBxj1qRUHwKkymSY8l3psvCzAL5tofNcihg9WDG072EZ4bVad6rJnPXIM"
_PAIR_DIGITS = tuple(a + b for a in _DIGITS for b in _DIGITS)


def encode_declaration(payload: bytes, nonce: int) -> str:
    """Encode a declaration envelope, including the leading exclamation mark."""
    if not isinstance(payload, bytes) or not payload.startswith(b"!v=2&"):
        raise ValueError("A v2 declaration envelope is required")
    if type(nonce) is not int or not 0 <= nonce < 2**32:
        raise ValueError("Declaration nonce must be an unsigned 32-bit integer")
    prefix = nonce.to_bytes(4, "little")
    base_hash = sha256(_BUILD_CONSTANT + prefix)
    encrypted = bytearray()
    for block_index, offset in enumerate(range(0, len(payload), 32)):
        block_hash = base_hash.copy()
        block_hash.update(block_index.to_bytes(4, "big"))
        mask = block_hash.digest()
        chunk = payload[offset : offset + 32]
        n = len(chunk)
        encrypted.extend((int.from_bytes(chunk, "big") ^ int.from_bytes(mask[:n], "big")).to_bytes(n, "big"))
    mac_hash = base_hash.copy()
    mac_hash.update(encrypted)
    frame = prefix + mac_hash.digest()[:3] + encrypted
    output = ["201"]
    append = output.append
    pairs = _PAIR_DIGITS
    digits = _DIGITS
    full_end = len(frame) & ~3
    for offset in range(0, full_end, 4):
        hi, lo = divmod(int.from_bytes(frame[offset : offset + 4], "big"), 3844)
        top, mid = divmod(hi, 3844)
        append(pairs[top])
        append(pairs[mid])
        append(pairs[lo])
    rem = len(frame) - full_end
    if rem:
        number = int.from_bytes(frame[full_end:], "big")
        if rem == 1:
            append(pairs[number])
        elif rem == 2:
            hi, lo = divmod(number, 3844)
            append(digits[hi])
            append(pairs[lo])
        else:
            hi, lo = divmod(number, 3844)
            top, mid = divmod(hi, 3844)
            append(digits[top])
            append(pairs[mid])
            append(pairs[lo])
    return "".join(output)


@dataclass(frozen=True)
class DeclarationTokenProvider:
    """One software device identity with fresh timestamps and nonces per call.

    The default board is unspecified; callers can supply accurate device facts.
    Synthetic identity and declaration values do not establish attestation.
    """

    device_id: str = field(default_factory=lambda: secrets.token_hex(8), repr=False)
    model: str = "SM-S948N"
    release: str = "17"
    manufacturer: str = "samsung"
    board: str = ""
    sdk_int: int = 37
    strongbox: bool = False
    op_id: int = 288904575606514493
    sdk_version: str = "2.0.3"
    timestamp_ms_provider: Callable[[], int] | None = field(default=None, repr=False, compare=False)
    nonce_provider: Callable[[], int] | None = field(default=None, repr=False, compare=False)
    _managed: bool = field(default=False, repr=False, compare=False)

    if TYPE_CHECKING:
        _template: tuple[bytes, bytes] = field(init=False)

    def __post_init__(self) -> None:
        for value in (self.device_id, self.model, self.release, self.manufacturer, self.board):
            if not isinstance(value, str) or len(value) > 1024:
                raise ValueError("Invalid declaration device fact")
        if not self.device_id or not self.model or not self.release:
            raise ValueError("Declaration identity, model and release are required")
        if type(self.sdk_int) is not int or not 1 <= self.sdk_int < 2**31:
            raise ValueError("Invalid declaration SDK level")
        if type(self.strongbox) is not bool:
            raise ValueError("Declaration StrongBox flag must be boolean")
        if type(self.op_id) is not int or not 0 < self.op_id < 2**63:
            raise ValueError("Declaration op id must be a positive 64-bit integer")
        if not isinstance(self.sdk_version, str) or not self.sdk_version or "&" in self.sdk_version:
            raise ValueError("Declaration SDK version must be nonempty field text")
        for provider in (self.timestamp_ms_provider, self.nonce_provider):
            if provider is not None and not callable(provider):
                raise TypeError("Declaration input providers must be callable")
        suffix = (
            f"&st=Android&sv={self.sdk_version}&ai=korailplus"
            f"&os={self._b64(self.release)}"
            f"&dm={self._b64(self.model)}"
            f"&iid={self._b64(self.device_id)}"
        )
        object.__setattr__(
            self, "_template", (f"!v=2&es={self.op_id}&ts=".encode("ascii"), suffix.encode("ascii"))
        )

    @staticmethod
    def _b64(value: str) -> str:
        return base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii").rstrip("=")

    def __call__(self, context: DynapathRequestContext | None = None) -> str:
        stamp = self.timestamp_ms_provider() if self.timestamp_ms_provider else time.time_ns() // 1_000_000
        nonce = self.nonce_provider() if self.nonce_provider else secrets.randbits(32)
        if type(stamp) is not int or not 0 <= stamp < 2**63:
            raise ValueError("Invalid declaration timestamp")
        prefix, suffix = self._template
        return encode_declaration(prefix + str(stamp).encode("ascii") + suffix, nonce)
