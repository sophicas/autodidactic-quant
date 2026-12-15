"""Read one authorised scope per transaction. Search never returns an approval."""

from __future__ import annotations

import json
import re

from .store import current, dump, identifier, require


def _controls(conn, scope):
    rows = conn.execute(
        """SELECT body FROM records r LEFT JOIN holds h ON r.id=h.id
                           WHERE scope=? AND (kind='exposure' OR (kind='hold' AND resolution IS NULL))
                           ORDER BY seq""",
        (scope,),
    )
    return [json.loads(r[0]) for r in rows]


def resume(conn, scope, study):
    """Keep independent task heads, including a visible gap for invalidated work."""
    rows = conn.execute(
        """SELECT h.task,h.id,r.body,i.cause FROM heads h JOIN records r ON r.id=h.id
                           LEFT JOIN invalid i ON i.id=h.id WHERE h.scope=? AND h.study=? ORDER BY h.task""",
        (scope, identifier(study)),
    )
    tasks = [
        dict(task=r["task"], previous=r["id"], withdrawn_by=r["cause"])
        if r["cause"]
        else json.loads(r["body"])
        for r in rows
    ]
    return {"tasks": tasks, "controls": _controls(conn, scope)}


def queue(conn, scope, after=0):
    """One batch of unresolved proposals. An unreviewed item remains in the queue."""
    require(type(after) is int and after >= 0, "Invalid cursor")
    rows = conn.execute(
        """SELECT r.seq,r.body FROM records r LEFT JOIN decisions d ON d.proposal=r.id
                           LEFT JOIN invalid i ON i.id=r.id
                           WHERE scope=? AND kind IN ('semantic','procedural')
                           AND i.id IS NULL AND d.proposal IS NULL AND r.seq>?
                           ORDER BY seq LIMIT 26""",
        (scope, after),
    ).fetchall()
    groups = {}
    for row in rows[:25]:
        item = json.loads(row["body"])
        groups.setdefault(item["topic"], []).append(item["id"])
    return {"pending": groups, "after": rows[24]["seq"] if len(rows) > 25 else None}


def history(conn, scope, study, after=0):
    """An audit index, including failed work and tombstones, without withdrawn text."""
    require(type(after) is int and after >= 0, "Invalid cursor")
    rows = conn.execute(
        """SELECT r.seq,r.at,r.id,r.kind,r.role,i.cause AS withdrawn_by,
                           json_extract(body,'$.outcome') AS outcome,
                           json_extract(body,'$.target') AS target FROM records r
                           LEFT JOIN invalid i ON i.id=r.id WHERE scope=? AND study=? AND seq>?
                           ORDER BY seq LIMIT 26""",
        (scope, identifier(study), after),
    ).fetchall()
    return {
        "records": [dict(r) for r in rows[:25]],
        "after": rows[24]["seq"] if len(rows) > 25 else None,
    }


def affected(conn, scope, key, after=0):
    """Which previously current items did this withdrawal invalidate?"""
    item = current(conn, scope, identifier(key))
    require(item["kind"] == "withdraw", "Expected withdrawal ID")
    require(type(after) is int and after >= 0, "Invalid cursor")
    rows = conn.execute(
        """SELECT r.id,r.study,r.seq,r.kind,r.role FROM invalid i
        JOIN records r ON r.id=i.id WHERE i.cause=? AND r.scope=?
        AND r.seq>? ORDER BY r.seq LIMIT 26""",
        (key, scope, after),
    ).fetchall()
    return {
        "affected": [dict(r) for r in rows[:25]],
        "after": rows[24]["seq"] if len(rows) > 25 else None,
    }


def inspect(conn, scope, key):
    """Explicit review and provenance lookup, separate from normal retrieval."""
    item = current(conn, scope, identifier(key))
    result = {"record": item}
    if item["kind"] in {"semantic", "procedural"}:
        row = conn.execute(
            "SELECT review,accepted FROM decisions WHERE proposal=?", (key,)
        ).fetchone()
        result["review"] = row["review"] if row else None
        result["status"] = (
            ("accepted" if row["accepted"] else "rejected") if row else "pending"
        )
        result["feedback"] = dict(
            conn.execute(
                """SELECT json_extract(body,'$.effect') AS effect,count(*)
            FROM records WHERE scope=? AND kind='feedback' AND json_extract(body,'$.target')=?
            GROUP BY effect""",
                (scope, key),
            )
        )
    return result


def recall(conn, scope, query, *, layer="guidance", budget=1024):
    """Bound optional context by UTF-8 bytes. Preserve complete records and mandatory controls."""
    require(type(budget) is int and 0 <= budget <= 32768, "Invalid byte budget")
    require(layer in {"guidance", "semantic", "procedural", "event"}, "Unknown layer")
    require(isinstance(query, str) and len(query) <= 240, "Expected short search text")
    terms = list(dict.fromkeys(re.findall(r"[^\W_]+", query, re.UNICODE)))
    require(0 < len(terms) <= 16, "Expected one to sixteen search terms")
    expr = " AND ".join('"' + term + '"' for term in terms)
    rows = conn.execute(
        """SELECT r.body,d.review FROM search JOIN records r ON r.seq=search.rowid
        LEFT JOIN decisions d ON d.proposal=r.id LEFT JOIN invalid i ON i.id=r.id
        WHERE search MATCH ? AND r.scope=? AND i.id IS NULL
          AND ((?='event' AND r.kind='event') OR (d.accepted=1 AND (?='guidance' OR r.kind=?)))
        ORDER BY (search.topic=? COLLATE NOCASE) DESC, r.seq DESC LIMIT 51""",
        (expr, scope, layer, layer, layer, query),
    )
    hits = []
    truncated = False
    for i, row in enumerate(rows):
        if i == 50:
            truncated = True
            break
        source = json.loads(row["body"])
        card = {
            k: source[k]
            for k in (
                "id",
                "kind",
                "study",
                "version",
                "topic",
                "summary",
                "conditions",
                "invalidate",
                "check",
                "evidence",
                "outcome",
            )
            if k in source
        }
        if row["review"]:
            card["review"] = row["review"]
        if len(dump(hits + [card]).encode("utf-8")) > budget:
            truncated = True
            continue
        hits.append(card)
    return {
        "controls": _controls(conn, scope),
        "matches": hits,
        "truncated": truncated,
        "optional_bytes": len(dump(hits).encode("utf-8")) if hits else 0,
    }
