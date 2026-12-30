"""CLI for explicitly supplied JSON state. It never scans files automatically."""
import argparse
import json
import sys
from pathlib import Path
from .store import Memory, ConflictError, IntegrityError, MAX_BACKUP

def main(argv=None):
    parser = argparse.ArgumentParser(prog="aios-memory")
    parser.add_argument("--db", required=True, help="Local SQLite database path")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("checkpoint")
    add.add_argument("project")
    add.add_argument("--expected", type=int, required=True)
    add.add_argument("--state", type=Path, required=True)
    for command in ("latest", "history"):
        sub.add_parser(command).add_argument("project")
    sub.add_parser("verify")
    for command in ("export", "restore"):
        sub.add_parser(command).add_argument("file", type=Path)
    args = parser.parse_args(argv)
    try:
        with Memory(args.db) as memory:
            if args.command == "checkpoint":
                result = memory.checkpoint(args.project, json.loads(args.state.read_text(encoding="utf-8")),
                                           expected_revision=args.expected)
            elif args.command in ("latest", "history"):
                result = getattr(memory, args.command)(args.project)
            elif args.command == "verify":
                result = {"verified": memory.verify()}
            elif args.command == "export":
                data = memory.export()
                with args.file.open("xb") as output:
                    output.write(data)
                result = {"bytes": len(data)}
            else:
                with args.file.open("rb") as source:
                    result = {"restored": memory.restore(source.read(MAX_BACKUP + 1))}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError, ConflictError, IntegrityError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
