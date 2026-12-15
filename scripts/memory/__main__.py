"""Run with python -m scripts.memory. Research Director only, using a separate shared-research store."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from . import read, store


def unique(pairs):
    obj = dict(pairs)
    store.require(len(obj) == len(pairs), "Duplicate field")
    return obj


def load_input(name):
    if name == "-":
        data = sys.stdin.buffer.read(65537)
    else:
        path = Path(name).resolve(strict=True)
        store.require(
            path.is_file() and not path.is_relative_to(store.ROOT),
            "Use a released JSON file outside the skill",
        )
        with path.open("rb") as src:
            data = src.read(65537)
    store.require(len(data) <= 65536, "Record too large")
    return json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique)


def parser():
    p = argparse.ArgumentParser(prog="python -m scripts.memory", description=__doc__)
    p.add_argument(
        "--store",
        required=True,
        help="Dedicated absolute .sqlite3 path outside the skill",
    )
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="Create an empty notebook without overwriting")
    for command in (
        "write",
        "resume",
        "recall",
        "history",
        "get",
        "pending",
        "affected",
    ):
        op = sub.add_parser(command)
        op.add_argument("--scope", required=True, help="Exact permitted reuse scope")
        if command == "write":
            op.add_argument(
                "--input", required=True, help="External JSON record or - for stdin"
            )
        if command in {"resume", "history"}:
            op.add_argument("--study", required=True)
        if command in {"pending", "history", "affected"}:
            op.add_argument("--after", type=int, default=0)
        if command in {"get", "affected"}:
            op.add_argument("--id", required=True)
        if command == "recall":
            op.add_argument("--query", required=True)
            op.add_argument(
                "--layer",
                choices=("guidance", "semantic", "procedural", "event"),
                default="guidance",
            )
            op.add_argument(
                "--bytes", type=int, default=1024, help="Optional context only"
            )
    return p


def run(args):
    command = args.command
    with store.connect(args.store, create=command == "init") as conn:
        if command == "init":
            return {"created": True}
        scope = store.identifier(args.scope)
        if command == "write":
            return store.write(conn, scope, load_input(args.input))
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        if command == "resume":
            return read.resume(conn, scope, args.study)
        if command == "history":
            return read.history(conn, scope, args.study, args.after)
        if command == "pending":
            return read.queue(conn, scope, args.after)
        if command == "affected":
            return read.affected(conn, scope, args.id, args.after)
        if command == "get":
            return read.inspect(conn, scope, args.id)
        return read.recall(conn, scope, args.query, layer=args.layer, budget=args.bytes)


def main(argv=None):
    try:
        result = run(parser().parse_args(argv))
        print(store.dump(result))
        return 0
    except (ValueError, OSError, sqlite3.Error, RecursionError) as exc:
        print(store.dump({"error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
