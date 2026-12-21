"""Secret storage: macOS Keychain via `keyring`, with a 0600 file fallback.

Set FAMILYAGENT_SECRET_BACKEND=file to force the file store (used by tests and
on machines without a keyring daemon).
"""
from __future__ import annotations

import json
import logging
import os
import threading

from .config import data_dir

SERVICE = "com.familyagent"
log = logging.getLogger(__name__)
_lock = threading.Lock()


def _use_file(*, allow_fallback: bool = True) -> bool:
    if os.environ.get("FAMILYAGENT_SECRET_BACKEND") == "file":
        return True
    if not allow_fallback:
        return False
    try:
        import keyring
        from keyring.backends import fail

        return isinstance(keyring.get_keyring(), fail.Keyring)
    except Exception:  # pragma: no cover - keyring import problems
        return True


def _file():
    return data_dir() / "secrets.json"


def _read_file() -> dict[str, str]:
    f = _file()
    if not f.exists():
        return {}
    return json.loads(f.read_text())


def _write_file(data: dict[str, str]) -> None:
    f = _file()
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    os.chmod(tmp, 0o600)
    tmp.replace(f)


def get_secret(name: str, *, allow_fallback: bool = True) -> str | None:
    if _use_file(allow_fallback=allow_fallback):
        with _lock:
            return _read_file().get(name)
    import keyring

    return keyring.get_password(SERVICE, name)


def set_secret(name: str, value: str, *, allow_fallback: bool = True) -> None:
    if _use_file(allow_fallback=allow_fallback):
        with _lock:
            data = _read_file()
            data[name] = value
            _write_file(data)
        return
    import keyring

    keyring.set_password(SERVICE, name, value)


def delete_secret(name: str) -> None:
    if _use_file():
        with _lock:
            data = _read_file()
            data.pop(name, None)
            _write_file(data)
        return
    import keyring
    from keyring.errors import PasswordDeleteError

    try:
        keyring.delete_password(SERVICE, name)
    except PasswordDeleteError:
        pass
