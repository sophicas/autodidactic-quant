"""A SQLite notebook maintained by the Research Director for the storage of released material, outside the skill."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP_ID = 0x41514D31
ROLES = {"RD", "RA", "DE", "QR", "QD", "MV", "PM", "RM", "PRA"}
KINDS = {
    "event",
    "checkpoint",
    "hold",
    "resolve",
    "exposure",
    "semantic",
    "procedural",
    "review",
    "withdraw",
    "feedback",
}
SCHEMA = f"""
BEGIN;
PRAGMA application_id={APP_ID};
PRAGMA user_version=1;
CREATE TABLE records(
 seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, scope TEXT NOT NULL,
 study TEXT NOT NULL, role TEXT NOT NULL, kind TEXT NOT NULL, at TEXT NOT NULL,
 body TEXT NOT NULL);
CREATE INDEX by_scope ON records(scope,kind,study,seq);
CREATE TRIGGER immutable BEFORE UPDATE ON records BEGIN SELECT RAISE(ABORT,'immutable'); END;
CREATE TRIGGER retain BEFORE DELETE ON records BEGIN SELECT RAISE(ABORT,'immutable'); END;
CREATE TABLE dependencies(parent TEXT REFERENCES records(id), child TEXT REFERENCES records(id),
 PRIMARY KEY(parent,child));
CREATE TABLE invalid(id TEXT PRIMARY KEY REFERENCES records(id), cause TEXT REFERENCES records(id));
CREATE TABLE decisions(proposal TEXT PRIMARY KEY REFERENCES records(id), review TEXT REFERENCES records(id),
 accepted INTEGER NOT NULL);
CREATE TABLE holds(id TEXT PRIMARY KEY REFERENCES records(id), resolution TEXT REFERENCES records(id));
CREATE TABLE heads(scope TEXT, study TEXT, task TEXT, id TEXT REFERENCES records(id),
 PRIMARY KEY(scope,study,task));
CREATE VIRTUAL TABLE search USING fts5(topic,summary,conditions,tokenize='unicode61');
COMMIT;
"""


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def identifier(value):
    require(
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}", value),
        "Expected a short identifier",
    )
    return value


def dump(value):
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


@contextmanager
def connect(path, *, create=False):
    """Require a dedicated, existing parent. Never open a different SQLite file for writes."""
    raw = Path(path).expanduser()
    db = raw.resolve()
    require(
        raw.is_absolute()
        and db == raw
        and not db.is_relative_to(ROOT)
        and db.suffix == ".sqlite3"
        and db.parent.is_dir(),
        "Use an absolute external .sqlite3 path in a private directory",
    )
    if create:
        os.close(os.open(db, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    require(
        db.is_file() and db.stat().st_nlink == 1, "Expected a dedicated memory file"
    )
    with closing(
        sqlite3.connect(db.as_uri() + "?mode=rw", uri=True, isolation_level=None)
    ) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
        if create:
            conn.executescript(SCHEMA)
        require(
            conn.execute("PRAGMA application_id").fetchone()[0] == APP_ID
            and conn.execute("PRAGMA user_version").fetchone()[0] == 1,
            "Unknown memory database or schema",
        )
        yield conn


# All text must already be released for the audience of this database.
COMMON = {
    "id",
    "kind",
    "study",
    "version",
    "role",
    "actor",
    "summary",
    "evidence",
    "visibility",
}
FIELDS = {
    "event": {"outcome", "parents", "topic"},
    "checkpoint": {"task", "previous", "parents", "next", "remaining"},
    "hold": set(),
    "resolve": {"target"},
    "exposure": set(),
    "semantic": {"topic", "parents", "conditions", "invalidate"},
    "procedural": {"topic", "parents", "conditions", "invalidate", "check"},
    "review": {"target", "decision"},
    "withdraw": {"target"},
    "feedback": {"target", "effect"},
}


def validate(item):
    require(type(item) is dict, "Expected one JSON record")
    kind = identifier(item.get("kind"))
    require(
        kind in KINDS and item.keys() == COMMON | FIELDS[kind],
        "Missing or unexpected fields for this record type",
    )
    require(
        item["visibility"] == "released",
        "Only material released for this store is eligible",
    )
    for key in item:
        value = item[key]
        if key == "parents":
            require(
                isinstance(value, list) and len(value) <= 64,
                "Expected up to 64 parent IDs",
            )
            require(len(set(map(identifier, value))) == len(value), "Duplicate parent")
        elif key == "previous" and value is None:
            continue
        elif key in {"summary", "conditions", "invalidate", "next", "remaining"}:
            require(
                isinstance(value, str) and value.strip() and len(value) <= 480,
                "Expected non-empty text of at most 480 characters",
            )
        else:
            identifier(value)
    require(item["role"] in ROLES, "Unknown role")
    if kind == "review":
        require(item["decision"] in {"accept", "reject"}, "Expected accept or reject")
    if kind == "feedback":
        require(
            item["effect"]
            in {"helped", "missed", "false_alarm", "duplicate", "neutral"},
            "Unknown feedback",
        )


def current(conn, scope, key):
    row = conn.execute(
        """SELECT r.body FROM records r LEFT JOIN invalid i ON i.id=r.id
                          WHERE r.scope=? AND r.id=? AND i.id IS NULL""",
        (scope, key),
    ).fetchone()
    require(row, "Record unavailable for this scope")
    return json.loads(row[0])


def accepted(conn, key):
    return conn.execute(
        "SELECT 1 FROM decisions WHERE proposal=? AND accepted=1", (key,)
    ).fetchone()


def _check(conn, scope, item):
    kind = item["kind"]
    if kind == "checkpoint":
        row = conn.execute(
            "SELECT id FROM heads WHERE scope=? AND study=? AND task=?",
            (scope, item["study"], item["task"]),
        ).fetchone()
        require(
            (row[0] if row else None) == item["previous"],
            "Stale checkpoint. Resume first",
        )
    parents = item.get("parents", [])
    if kind in {"semantic", "procedural"}:
        require(parents, "A lesson needs underlying evidence")
    for key in parents:
        parent = current(conn, scope, key)
        require(
            parent["kind"] in {"event", "semantic", "procedural"}, "Invalid source type"
        )
        if parent["kind"] != "event":
            require(accepted(conn, key), "Pending or rejected source")
    if "target" not in item:
        return
    key = item["target"]
    target = current(conn, scope, key)
    lesson = target["kind"] in {"semantic", "procedural"}
    if kind == "withdraw":
        require(
            lesson or target["kind"] in {"event", "checkpoint"},
            "Cannot withdraw controls",
        )
    elif kind == "resolve":
        require(
            target["kind"] == "hold"
            and target["role"] == item["role"]
            and target["study"] == item["study"],
            "Hold owner or study mismatch",
        )
        require(
            conn.execute(
                "SELECT 1 FROM holds WHERE id=? AND resolution IS NULL", (key,)
            ).fetchone(),
            "Hold already resolved",
        )
    elif kind == "feedback":
        require(lesson and accepted(conn, key), "Feedback needs an accepted lesson")
    elif kind == "review":
        require(
            lesson
            and item["study"] == target["study"]
            and item["version"] == target["version"],
            "Review must match the proposal and version",
        )
        require(
            target["actor"].casefold() != item["actor"].casefold(),
            "Self-review cannot publish",
        )
        require(
            not conn.execute(
                "SELECT 1 FROM decisions WHERE proposal=?", (key,)
            ).fetchone(),
            "Already reviewed. Propose a new version",
        )


def _project(conn, scope, item, seq):
    key, kind, target = item["id"], item["kind"], item.get("target")
    conn.executemany(
        "INSERT INTO dependencies VALUES(?,?)",
        ((parent, key) for parent in item.get("parents", [])),
    )
    if kind in {"review", "feedback"}:
        conn.execute("INSERT INTO dependencies VALUES(?,?)", (target, key))
    if kind == "checkpoint":
        conn.execute(
            """INSERT INTO heads VALUES(?,?,?,?) ON CONFLICT(scope,study,task)
                        DO UPDATE SET id=excluded.id""",
            (scope, item["study"], item["task"], key),
        )
    elif kind == "review":
        conn.execute(
            "INSERT INTO decisions VALUES(?,?,?)",
            (target, key, item["decision"] == "accept"),
        )
    elif kind == "hold":
        conn.execute("INSERT INTO holds VALUES(?,NULL)", (key,))
    elif kind == "resolve":
        conn.execute("UPDATE holds SET resolution=? WHERE id=?", (key, target))
    elif kind == "withdraw":
        conn.execute(
            """WITH RECURSIVE affected(id) AS (
                          SELECT ? UNION SELECT d.child FROM dependencies d JOIN affected a ON d.parent=a.id)
                        INSERT OR IGNORE INTO invalid SELECT id,? FROM affected""",
            (target, key),
        )
        conn.execute(
            "DELETE FROM search WHERE rowid IN (SELECT seq FROM records JOIN invalid USING(id) WHERE cause=?)",
            (key,),
        )
    if kind == "event":
        conn.execute(
            "INSERT INTO search(rowid,topic,summary,conditions) VALUES(?,?,?,?)",
            (seq, item["topic"], item["summary"], ""),
        )
    elif kind == "review" and item["decision"] == "accept":
        lesson = current(conn, scope, target)
        conn.execute(
            """INSERT INTO search(rowid,topic,summary,conditions)
                        SELECT seq,?,?,? FROM records WHERE id=?""",
            (lesson["topic"], lesson["summary"], lesson["conditions"], target),
        )


def write(conn, scope, item):
    """Serialise updates and advance indexes and review state in the same commit."""
    conn.execute("BEGIN IMMEDIATE")
    with conn:
        return append_record(conn, scope, item)


def append_record(conn, scope, item):
    """Append inside the caller's transaction, including all dependency checks."""
    require(conn.in_transaction, "Record requires an active transaction")
    identifier(scope)
    validate(item)
    body = dump(item)
    old = conn.execute(
        "SELECT scope,body FROM records WHERE id=?", (item["id"],)
    ).fetchone()
    if old:
        require(
            tuple(old) == (scope, body), "ID already used for a different write"
        )
        return {"id": item["id"], "recorded": False}
    _check(conn, scope, item)
    seq = conn.execute(
        """INSERT INTO records(id,scope,study,role,kind,at,body)
                          VALUES(?,?,?,?,?,?,?)""",
        (
            item["id"],
            scope,
            item["study"],
            item["role"],
            item["kind"],
            datetime.now(timezone.utc).isoformat(),
            body,
        ),
    ).lastrowid
    _project(conn, scope, item, seq)
    return {"id": item["id"], "recorded": True}
