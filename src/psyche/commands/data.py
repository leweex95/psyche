"""Explicit export and local deletion commands."""
import json
from pathlib import Path

import typer

from .runtime import console, services

def export(file: Path = typer.Argument(...)):
    """Export local data to JSON (unencrypted; keep the destination private)."""
    _, db = services()
    sessions = db.list_sessions()
    payload = {"sessions": sessions, "transcripts": {s[0]: db.get_messages(s[0]) for s in sessions},
               "memories": db.list_memories(), "documents": db.documents()}
    db.close()
    file.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    console.print(f"Unencrypted export created: {file}")


def delete_local_data(confirm: bool = typer.Option(False, "--confirm")):
    """Delete local database and wrapped key (does not guarantee physical erasure)."""
    config, db = services()
    db.close()
    if not confirm:
        raise typer.BadParameter("Irreversible. Repeat with --confirm.")
    for name in ("psyche.db", "psyche.db-wal", "psyche.db-shm", "psyche.db-journal", "database.dpapi"):
        path = config.data_dir / name
        if path.is_file():
            path.unlink()
    try:
        config.data_dir.rmdir()
    except OSError:
        pass
    console.print("Local data files deleted. This does not erase SSD remnants or provider-side copies.")
