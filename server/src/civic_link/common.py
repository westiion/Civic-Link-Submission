"""Data paths and read-only corpus access for the local app."""
import hashlib
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[2]


def digest(value):
    return hashlib.sha256(value.encode("utf-8") if isinstance(value, str) else value).hexdigest()


def connect(path, readonly=True):
    if not readonly:
        raise ValueError("The application corpus is read-only")
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db
