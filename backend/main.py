"""
myAISky 백엔드 (FastAPI)

- GET /            : 대시보드 HTML (frontend/index.html)
- GET /static/...  : frontend/ 정적 파일 (css, js, images)
- GET /api/weather : 현재 기상 데이터 조회 + SQLite 적재
- GET /api/logs    : 적재된 기상 로그 조회 (최신순, limit/offset)

실행: 프로젝트 루트에서 run.bat 또는
      python -m uvicorn backend.main:app --reload
"""
from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import List

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .database import fetch_weather_logs, init_db, insert_weather_log
from .weather import KST, SOURCE_NAME, WeatherResponse, get_weather

BACKEND_DIR = Path(__file__).resolve().parent
ROOT_DIR = BACKEND_DIR.parent
FRONTEND_DIR = ROOT_DIR / "frontend"


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()          # 서버 시작 시 weather_logs.db 자동 생성
    yield


app = FastAPI(title="myAISky", version="0.2.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


class LogRecord(BaseModel):
    id: int
    temperature: float
    condition: str
    timestamp: str
    source: str


@app.get("/", response_class=FileResponse)
def index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html", media_type="text/html; charset=utf-8")


@app.get("/api/weather", response_model=WeatherResponse)
def api_weather() -> WeatherResponse:
    data, from_cache = get_weather()

    # 새로 받아온 값만 적재한다(캐시 응답은 중복 저장하지 않음).
    # 온도가 없는 fallback 데이터는 적재하지 않는다(temperature NOT NULL).
    if not from_cache and data.temperature is not None:
        try:
            insert_weather_log(
                temperature=data.temperature,
                condition=data.condition,
                timestamp=datetime.now(KST).isoformat(timespec="seconds"),
                source=SOURCE_NAME,
            )
        except Exception as exc:  # 적재 실패가 날씨 응답을 막지 않도록 함
            print(f"[db] 적재 실패: {exc}")

    return data


@app.get("/api/logs", response_model=List[LogRecord])
def api_logs(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> List[LogRecord]:
    return [LogRecord(**row) for row in fetch_weather_logs(limit=limit, offset=offset)]


if __name__ == "__main__":
    # `python backend/main.py` 로 직접 실행해도 패키지 import가 되도록 루트를 경로에 추가
    import uvicorn

    sys.path.insert(0, str(ROOT_DIR))
    uvicorn.run("backend.main:app", host="127.0.0.1", port=8000, reload=False)
