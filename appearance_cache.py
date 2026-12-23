"""Reuse deterministic photo measurements, invalidating them when image bytes change."""
from collections import OrderedDict
import gzip
import hashlib
import json
from functools import lru_cache
from pathlib import Path
import sqlite3
from threading import Lock, local

VERSION = "1"
SEED = Path(__file__).resolve().parent / "data" / "fine-appearance-v1.json.gz"
_database = None
_thread = local()
_memory = OrderedDict()
_guard = Lock()


def configure(directory):
    global _database
    _database = Path(directory) / "fine-appearance-cache.sqlite3"
    try:
        with sqlite3.connect(_database, timeout=2) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("CREATE TABLE IF NOT EXISTS appearance (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    except sqlite3.Error:
        _database = None


@lru_cache(maxsize=16000)
def fingerprint(path, stamp, size, changed):
    with open(path, "rb") as photo:
        return hashlib.file_digest(photo, "sha256").hexdigest()


@lru_cache(maxsize=1)
def seed():
    try:
        with gzip.open(SEED, "rt", encoding="utf-8") as source:
            return json.load(source)
    except (OSError, ValueError):
        return {}


def disk():
    if _database is None:
        return None
    if not getattr(_thread, "connection", None):
        connection = sqlite3.connect(_database, timeout=1)
        connection.execute("PRAGMA synchronous=NORMAL")
        _thread.connection = connection
    return _thread.connection


def stored(key):
    with _guard:
        if key in _memory:
            _memory.move_to_end(key)
            return _memory[key]
    if key in seed():
        return seed()[key]
    try:
        connection = disk()
        if connection is not None:
            row = connection.execute("SELECT value FROM appearance WHERE key=?", (key,)).fetchone()
            if row:
                return json.loads(row[0])
    except (sqlite3.Error, ValueError):
        pass
    return None


def measure(kind, path, role, color, compute):
    stat = path.stat()
    digest = fingerprint(str(path), stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns)
    key = "|".join((VERSION, kind, role, color or "", digest))
    value = stored(key)
    if value is not None:
        return value
    result = compute((stat.st_mtime_ns,stat.st_ctime_ns,stat.st_size))
    if result:
        with _guard:
            _memory[key] = result
            if len(_memory) > 24000:
                _memory.popitem(last=False)
        try:
            connection = disk()
            if connection is not None:
                with connection:
                    connection.execute("INSERT OR IGNORE INTO appearance VALUES (?,?)",
                                       (key, json.dumps(result, ensure_ascii=False, separators=(",", ":"))))
        except sqlite3.Error:
            pass
    return result
