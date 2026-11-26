"""User-bound Windows DPAPI storage. No plaintext-token fallback."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import tempfile


class ConfigurationError(RuntimeError):
    pass


def validate_profile(profile: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", profile):
        raise ConfigurationError("Profile must contain 1-40 letters, numbers, underscores, or hyphens.")
    return profile


def _crypt(data: bytes, *, decrypt: bool = False) -> bytes:
    if os.name != "nt":
        raise ConfigurationError("This build requires Windows for encrypted credential storage.")

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

    source_buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    flags = 0x1  # CRYPTPROTECT_UI_FORBIDDEN; user-bound, not machine-bound.
    if decrypt:
        fn = crypt32.CryptUnprotectData
        fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                       ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
        args = (ctypes.byref(source), None, None, None, None, flags, ctypes.byref(target))
    else:
        fn = crypt32.CryptProtectData
        fn.argtypes = [ctypes.POINTER(Blob), wintypes.LPCWSTR, ctypes.c_void_p,
                       ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
        args = (ctypes.byref(source), "Gmail Code MCP", None, None, None, flags, ctypes.byref(target))
    fn.restype = wintypes.BOOL
    if not fn(*args):
        raise ConfigurationError("Windows could not access this user's encrypted credentials.")
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(target.pbData, ctypes.c_void_p))


class CredentialStore:
    def __init__(self, profile: str = "default", directory: Path | None = None):
        self.profile = validate_profile(profile)
        configured = os.environ.get("GMAIL_CODE_MCP_DATA_DIR")
        root = directory or (Path(configured) if configured else
                             Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "GmailCodeMCP")
        self.path = root / f"{self.profile}.dpapi"

    def load(self) -> dict | None:
        if not self.path.exists():
            return None
        try:
            value = json.loads(_crypt(self.path.read_bytes(), decrypt=True))
            if not isinstance(value, dict):
                raise ValueError()
            return value
        except (OSError, ValueError) as exc:
            raise ConfigurationError("Stored authorization could not be loaded; authorize again locally.") from exc

    def save(self, value: dict) -> None:
        encrypted = _crypt(json.dumps(value).encode("utf-8"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as stream:
                temp_path = Path(stream.name)
                stream.write(encrypted)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, self.path)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def delete(self) -> None:
        self.path.unlink(missing_ok=True)
