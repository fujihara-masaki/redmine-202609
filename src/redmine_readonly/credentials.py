from __future__ import annotations

import ctypes
import os
import re
import stat
import unicodedata
from pathlib import Path

from .errors import AppError

MAX_API_KEY_FILE_BYTES = 4096


def _require_local_drive(path: Path) -> None:
    if os.name != "nt":
        return
    # A drive letter can refer to a mapped share. DRIVE_FIXED is 3.
    if (
        not re.fullmatch(r"[A-Za-z]:\\", path.anchor)
        or ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3
    ):
        raise AppError("api_key_file must be on a fixed local drive")


def _require_outside_repository(path: Path) -> None:
    # Also protect a source installation extracted without Git metadata.
    source = Path(__file__).resolve().parents[1]
    if source.name == "src" and path.is_relative_to(source.parent):
        raise AppError("api_key_file must be outside Git repositories")
    for parent in path.parents:
        marker = parent / ".git"
        try:
            mode = marker.lstat().st_mode
            if stat.S_ISDIR(mode):
                # A worktree has a Git directory with HEAD, or a gitfile.
                (marker / "HEAD").lstat()
        except FileNotFoundError:
            continue
        raise AppError("api_key_file must be outside Git repositories")


def _require_regular_file(info: os.stat_result) -> None:
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise AppError("api_key_file must be a regular file without links")


def _validated_path(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or value.startswith("//"):
        raise AppError("api_key_file must be an absolute local path without '..'")
    _require_local_drive(path)
    if os.name == "nt" and any(
        ":" in part or part.endswith((".", " ")) or Path(part).is_reserved()
        for part in path.parts[1:]
    ):
        raise AppError("api_key_file contains an unsupported path component")

    # Check parents before their children, so ordinary links and junctions
    # are rejected without following them to the target file.
    for component in (*reversed(path.parents), path):
        info = component.lstat()
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise AppError("api_key_file path must not contain links or reparse points")
    _require_regular_file(info)
    resolved = path.resolve(strict=True)  # Canonicalize aliases such as Windows 8.3.
    _require_local_drive(resolved)
    _require_outside_repository(resolved)
    return resolved


def _open_readonly(path: str, flags: int) -> int:
    # On POSIX, reject a replaced leaf symlink and avoid blocking on a FIFO.
    return os.open(
        path, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    )


def read_api_key(value: str) -> str:
    """Read one key from a bounded, regular file. Errors never include input."""
    try:
        path = _validated_path(value)
        with open(path, "rb", opener=_open_readonly) as stream:
            info = os.fstat(stream.fileno())
            _require_regular_file(info)
            if not os.path.samestat(info, path.stat()):
                raise AppError("api_key_file changed while opening")
            if info.st_size > MAX_API_KEY_FILE_BYTES:
                raise AppError("api_key_file exceeds the 4096-byte size limit")
            data = stream.read(MAX_API_KEY_FILE_BYTES + 1)
    except FileNotFoundError:
        raise AppError("api_key_file was not found") from None
    except (OSError, RuntimeError, ValueError):
        raise AppError("api_key_file could not be read") from None

    if len(data) > MAX_API_KEY_FILE_BYTES:
        raise AppError("api_key_file exceeds the 4096-byte size limit")
    try:
        key = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise AppError("api_key_file must be valid UTF-8") from None
    if key.endswith("\r\n"):
        key = key[:-2]
    else:
        key = key.removesuffix("\n")
    if not key or any(
        c.isspace() or unicodedata.category(c) in {"Cc", "Cf"} for c in key
    ):
        raise AppError(
            "api_key_file must contain one key without whitespace or controls"
        )
    return key
