"""
SQLite 적재 허브
- DB 파일: backend/weather_logs.db (없으면 자동 생성)
- 모든 쿼리는 파라미터 바인딩(?)을 사용해 SQL 인젝션을 막는다.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, List

DB_PATH = Path(__file__).resolve().parent / "weather_logs.db"

DEFAULT_SOURCE = "Korea Meteorological Administration (KMA)"

SCHEMA = """
CREATE TABLE IF NOT EXISTS weather_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    temperature REAL    NOT NULL,
    condition   TEXT    NOT NULL,
    timestamp   TEXT    NOT NULL,
    source      TEXT    NOT NULL DEFAULT 'Korea Meteorological Administration (KMA)'
);
CREATE INDEX IF NOT EXISTS idx_weather_logs_timestamp ON weather_logs (timestamp);
"""


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    """성공 시 commit, 예외 시 rollback 후 connection을 닫는다."""
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """DB 파일과 테이블을 만든다. 이미 있으면 아무것도 바꾸지 않는다.
    기존 테이블에 source 컬럼이 없으면 추가한다(마이그레이션)."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with get_connection() as conn:
        conn.executescript(SCHEMA)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(weather_logs)")}
        if "source" not in columns:
            # SQLite는 DDL에 바인딩(?)을 쓸 수 없으므로 고정 상수를 리터럴로 넣는다(작은따옴표 없음).
            conn.execute(
                f"ALTER TABLE weather_logs ADD COLUMN source TEXT NOT NULL DEFAULT '{DEFAULT_SOURCE}'"
            )


def insert_weather_log(temperature: float, condition: str, timestamp: str, source: str) -> int:
    """기상 데이터 한 건을 적재하고 새 row id를 반환한다."""
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO weather_logs (temperature, condition, timestamp, source) VALUES (?, ?, ?, ?)",
            (temperature, condition, timestamp, source),
        )
        return int(cur.lastrowid)


def fetch_weather_logs(limit: int = 50, offset: int = 0) -> List[dict]:
    """최신순으로 기상 로그를 조회한다."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, temperature, condition, timestamp, source "
            "FROM weather_logs ORDER BY id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
    return [dict(row) for row in rows]
