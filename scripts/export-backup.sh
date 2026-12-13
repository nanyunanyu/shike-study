#!/usr/bin/env bash
# Run from the deployment's Compose directory. No application imports or uploads.
set -euo pipefail
umask 077

command_args=(exec -T app python -)
if [[ ${1:-} == --stopped ]]; then
    shift
    command_args=(run --rm --no-deps --pull never -T --entrypoint python app -)
fi
if [[ $# != 1 || $1 != /*.sqlite3 ]]; then
    echo "Usage: bash scripts/export-backup.sh [--stopped] /absolute/path/new.sqlite3" >&2
    exit 2
fi
output=$1
if [[ -e $output || -L $output ]]; then
    echo "Refusing to replace $output" >&2
    exit 1
fi
work=$(mktemp -d -- "$(dirname -- "$output")/.shike-export.XXXXXXXX")
trap 'rm -f -- "$work/database" "$work/digest"; rmdir -- "$work"' EXIT

# Only stdout carries the checksum header and raw SQLite bytes. Never allocate a TTY.
receive_snapshot() {
    local digest
    IFS= read -r digest
    [[ $digest =~ ^[0-9a-f]{64}$ ]] || return 1
    printf '%s\n' "$digest" > "$work/digest"
    cat > "$work/database"
}
docker compose "${command_args[@]}" <<'PY' | receive_snapshot
import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

with tempfile.TemporaryDirectory(dir="/tmp") as directory:
    path = Path(directory) / "snapshot.sqlite3"
    with closing(sqlite3.connect("file:/data/study.sqlite3?mode=ro", uri=True)) as source:
        with closing(sqlite3.connect(path)) as db:
            source.backup(db, pages=256)
            db.execute("PRAGMA journal_mode=DELETE")
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("SQLite integrity check failed")
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("SQLite foreign key check failed")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            tables = ("users", "plans", "days", "focus", "milestones", "messages", "sessions")
            counts = {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables}
            print(json.dumps({"version": version, "counts": counts}), file=sys.stderr)

    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        sys.stdout.buffer.write(digest.hexdigest().encode("ascii") + b"\n")
        stream.seek(0)
        shutil.copyfileobj(stream, sys.stdout.buffer)
PY

# Publish only after Compose exits successfully and the host copy matches.
digest=$(<"$work/digest")
actual=$(sha256sum < "$work/database")
if [[ ${actual%% *} != "$digest" ]]; then
    echo "Snapshot checksum mismatch" >&2
    exit 1
fi
ln -T -- "$work/database" "$output"
printf '%s  %s\n' "$digest" "$output"
