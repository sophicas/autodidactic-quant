"""Private store and isolated evaluator for the trusted offline custodian.

The custodian runs reviewed source as a different OS principal from the workers.
No worker-provided path, Python module, command or environment crosses this boundary.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path

from nacl.exceptions import CryptoError

from scripts.core.contracts import ContractError
from scripts.core.scope import canonical

ROOT = Path(__file__).resolve().parents[2]
DENIED = "Private custody could not be verified"
DDL = """
    CREATE TABLE log (seq INTEGER PRIMARY KEY, record BLOB NOT NULL);
    CREATE TRIGGER immutable_update BEFORE UPDATE ON log
      BEGIN SELECT RAISE(ABORT, 'immutable'); END;
    CREATE TRIGGER immutable_delete BEFORE DELETE ON log
      BEGIN SELECT RAISE(ABORT, 'immutable'); END;
    CREATE TABLE head (id INTEGER PRIMARY KEY CHECK (id=1), tag BLOB NOT NULL);
"""


def _require_private(path: Path, *, directory: bool = True) -> None:
    info = path.lstat()
    if (
        (directory and not stat.S_ISDIR(info.st_mode))
        or (not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ContractError("ISOLATION", DENIED)
    if os.name == "nt":
        try:
            import win32api
            import win32security as ws

            principal = ws.GetTokenInformation(
                ws.OpenProcessToken(win32api.GetCurrentProcess(), 8), ws.TokenUser
            )[0]
            sd = ws.GetFileSecurity(str(path), ws.OWNER_SECURITY_INFORMATION | ws.DACL_SECURITY_INFORMATION)
            acl = sd.GetSecurityDescriptorDacl()
            trusted = {ws.ConvertSidToStringSid(principal), "S-1-3-4", "S-1-5-18", "S-1-5-32-544"}
            if sd.GetSecurityDescriptorOwner() != principal or not acl or not acl.GetAceCount():
                raise ValueError
            for i in range(acl.GetAceCount()):
                ace = acl.GetAce(i)
                if (
                    ace[0][0] != ws.ACCESS_ALLOWED_ACE_TYPE
                    or ws.ConvertSidToStringSid(ace[-1]) not in trusted
                ):
                    raise ValueError
        except Exception as exc:
            raise ContractError("ISOLATION", DENIED) from exc
    elif info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise ContractError("ISOLATION", DENIED)


def private_root(directory, *, create=False) -> Path:
    root = Path(directory).absolute()
    if (
        root.resolve() != root
        or root.is_relative_to(ROOT)
        or root == Path(root.anchor)
        or root.is_symlink()
        or ".." in root.parts
    ):
        raise ContractError("ISOLATION", "Keep the desk in a private directory outside the project")
    if create:
        root.mkdir(mode=0o700)
    _require_private(root)
    return root


class Journal:
    """A private connection holds the write lock only while checking and appending."""

    def __init__(self, connection, box):
        self.db, self.box = connection, box
        self.events, self.previous = [], ""
        try:
            for seq, record in self.db.execute("SELECT seq, record FROM log ORDER BY seq"):
                row = json.loads(self.box.decrypt(record))
                if (
                    row["seq"] != len(self.events) + 1
                    or seq != row["seq"]
                    or row["previous"] != self.previous
                    or row["version"] != 1
                ):
                    raise ValueError
                self.events.append(row)
                self.previous = hashlib.sha256(record).hexdigest()
            tag = self.db.execute("SELECT tag FROM head WHERE id=1").fetchone()
            if self.events or tag:
                if not self.events or not tag or self.box.decrypt(tag[0]).decode() != self.previous:
                    raise ValueError
        except (ValueError, TypeError, KeyError, CryptoError) as exc:
            raise ContractError("LOG_INTEGRITY", "Cannot authenticate the custody log") from exc

    def append(self, **data):
        seq = len(self.events) + 1
        row = dict(version=1, previous=self.previous, seq=seq, **data)
        record = bytes(self.box.encrypt(canonical(row)))
        self.db.execute("INSERT INTO log VALUES (?,?)", (seq, record))
        self.previous = hashlib.sha256(record).hexdigest()
        tag = bytes(self.box.encrypt(self.previous.encode()))
        self.db.execute("INSERT OR REPLACE INTO head VALUES (1,?)", (tag,))
        self.events.append(row)
        return row


@contextmanager
def transaction(directory, box, *, create=False):
    path = private_root(directory, create=create) / "records.db"
    if create:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    _require_private(path, directory=False)
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = path.with_name(path.name + suffix)
        if sidecar.exists() or sidecar.is_symlink():
            try:
                _require_private(sidecar, directory=False)
            except FileNotFoundError:
                pass  # a concurrent commit removed its own journal
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=15)
    ) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        if create:
            db.executescript(DDL)
        db.execute("BEGIN IMMEDIATE")
        try:
            journal = Journal(db, box)
            if not create and not journal.events:
                raise ContractError("LOG_INTEGRITY", "Missing desk creation")
            yield journal
            db.commit()
        except BaseException:
            db.rollback()
            raise


CALCULATOR_PACKAGES = (
    "core",
    "data",
    "execution",
    "markets",
    "portfolio",
    "research",
    "risk",
    "validation",
)


def source_image():
    """Pin the custodian and calculator sources. Copy only the calculator into the child."""
    base = ROOT / "scripts"
    files = [base / "__init__.py", base / "registry.toml"]
    for package in (*CALCULATOR_PACKAGES, "control"):
        files.extend((base / package).glob("*.py"))
    image, hashes = {}, {}
    for path in sorted(files):
        relative = path.relative_to(ROOT)
        if path.resolve() != path or not path.is_file():
            raise ContractError("ISOLATION", DENIED)
        data = path.read_bytes()
        hashes[relative.as_posix()] = hashlib.sha256(data).hexdigest()
        if relative.parts[1] != "control":
            image[relative.as_posix()] = data
    fingerprint = hashlib.sha256(canonical(hashes))
    return image, fingerprint.hexdigest()


_EVALUATE = """
import json, sys
sys.path.insert(0, sys.argv[1])
from scripts.core.dispatch import _calculate
task = json.load(sys.stdin)
result = _calculate(**task)
sys.stdout.write(json.dumps(result, allow_nan=False, separators=(',', ':')))
"""


def isolated_run(directory: Path, expected: str, task: dict) -> dict:
    """Only the custodian runs the frozen calculator. It receives one immutable JSON input."""
    image, actual = source_image()
    if actual != expected:
        raise ContractError("BUILD_CHANGED", "Re-pin the evaluated build through a scope revision")
    with tempfile.TemporaryDirectory(dir=private_root(directory), prefix="evaluation-") as tmp:
        folder = Path(tmp)
        _require_private(folder)
        for name, data in image.items():
            destination = folder / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
        env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR") if key in os.environ}
        env.update(TEMP=tmp, TMP=tmp, TMPDIR=tmp)
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", _EVALUATE, tmp],
                input=canonical(task),
                cwd=tmp,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=120,
                close_fds=True,
            )
            if proc.returncode or len(proc.stdout) > 64 * 1024**2:
                raise ValueError
            return json.loads(proc.stdout)
        except (ValueError, subprocess.SubprocessError, OSError) as exc:
            raise ContractError(
                "EVALUATION_FAILED", "The isolated calculation failed or exceeded its limit"
            ) from exc
