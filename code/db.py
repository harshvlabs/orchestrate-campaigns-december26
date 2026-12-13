import sqlite3
from pathlib import Path


def connect_database(dataset_dir: Path, filename: str) -> sqlite3.Connection:
    connection = sqlite3.connect(dataset_dir / filename)
    connection.row_factory = sqlite3.Row
    return connection


def rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict]:
    return [dict(row) for row in rows]
