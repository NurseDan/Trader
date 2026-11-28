"""Local OS locks and persistent account binding, independent of database path."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
import sys
from pathlib import Path

from .domain import DomainError


class FileLock:
    def __init__(self, path: Path, code: str = "DATABASE_ALREADY_OWNED"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            info = os.fstat(self.fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise DomainError("INSECURE_LOCK_FILE")
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException as exc:
            os.close(self.fd)
            self.fd = None
            if isinstance(exc, DomainError):
                raise
            raise DomainError(code) from exc

    def close(self):
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
            self.fd = None


class AccountOwnership:
    def __init__(self, account_ref: str, database_id: str, *, registry_dir: Path | None = None):
        root = Path(registry_dir) if registry_dir else (Path.home() / "Library" / "Application Support" / "DobarQuant" / "account-bindings" if sys.platform == "darwin" else Path.home() / ".local" / "state" / "dobar-quant" / "account-bindings")
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise DomainError("INSECURE_ACCOUNT_REGISTRY")
        name = hashlib.sha256(("ALPACA:BROKER_PAPER:" + account_ref).encode()).hexdigest()
        self.lock = FileLock(root / f"{name}.lock", "ACCOUNT_ALREADY_OWNED")
        binding = root / f"{name}.json"
        try:
            if binding.exists():
                info = binding.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                    raise DomainError("INSECURE_ACCOUNT_BINDING")
                record = json.loads(binding.read_text())
                if record.get("database_id") != database_id:
                    raise DomainError("ACCOUNT_DATABASE_BINDING_CONFLICT")
            else:
                # Atomic rename while account lock is held; fsync file + directory.
                temporary = root / f"{name}.{os.getpid()}.tmp"
                with temporary.open("w") as stream:
                    json.dump({"version": 1, "database_id": database_id}, stream, sort_keys=True)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.chmod(temporary, 0o600)
                os.replace(temporary, binding)
                fd = os.open(root, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        except BaseException:
            self.lock.close()
            raise

    def close(self):
        self.lock.close()
