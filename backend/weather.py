"""
날씨 데이터 수집 모듈
데이터 소스: Korea Meteorological Administration (KMA) 초단기실황(getUltraSrtNcst)
              + 초단기예보(getUltraSrtFcst, 하늘상태 보완)
실패 시: 온도가 없는 fallback 응답 (DB에는 적재하지 않음)
"""
from __future__ import annotations

import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

import requests
from pydantic import BaseModel, Field

KST = timezone(timedelta(hours=9))

CITY_NAME = "서울"
SOURCE_NAME = "Korea Meteorological Administration (KMA)"

KMA_BASE_URL = "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0"
KMA_NX = int(os.getenv("KMA_NX", "55"))     # 기상청 격자 X (요청 기준값 55)
KMA_NY = int(os.getenv("KMA_NY", "127"))    # 기상청 격자 Y

REQUEST_TIMEOUT = 5      # 외부 API 타임아웃(초)
CACHE_TTL_SEC = 60       # 외부 호출 결과 캐시(초)


def get_kma_service_key() -> str:
    """인증키는 환경변수 KMA_SERVICE_KEY에서만 읽는다(코드·저장소에 키를 두지 않음)."""
    return os.getenv("KMA_SERVICE_KEY", "").strip()


def mask_secret(text: str) -> str:
    """로그 출력용: requests 예외 문자열에 섞인 serviceKey 값을 마스킹한다."""
    masked = re.sub(r"serviceKey=[^&\s'\"]+", "serviceKey=***", str(text))
    key = get_kma_service_key()
    return masked.replace(key, "***") if key else masked


class TrendPoint(BaseModel):
    time: str
    temperature: float


class WeatherResponse(BaseModel):
    city: str
    temperature: Optional[float] = None        # ℃
    condition: str
    humidity: Optional[float] = None           # %
    wind_speed: Optional[float] = None         # m/s
    source: str
    updated_at: str
    # 기상청 실황은 시간별 값을 주지 않으므로 항상 비어 있다.
    # 추세 차트는 프론트엔드가 DB 적재 기록(/api/logs)으로 그린다.
    hourly_trend: List[TrendPoint] = Field(default_factory=list)


# 기상청 초단기실황 PTY(강수형태) -> 한국어 상태
KMA_PTY_CONDITIONS = {
    0: "강수 없음", 1: "비", 2: "비/눈", 3: "눈",
    5: "빗방울", 6: "빗방울/눈날림", 7: "눈날림",
}

# 기상청 하늘상태(SKY) -> 한국어 상태 (초단기예보)
KMA_SKY_CONDITIONS = {1: "맑음", 3: "구름많음", 4: "흐림"}


def ultra_ncst_base(now: datetime) -> Tuple[str, str]:
    """초단기실황: 매시 정각 기준, 약 40분 뒤 제공 → 40분을 뺀 시각의 정시."""
    base = now - timedelta(minutes=40)
    return base.strftime("%Y%m%d"), base.strftime("%H00")


def ultra_fcst_base(now: datetime) -> Tuple[str, str]:
    """초단기예보: HH30 기준, 약 45분 뒤 제공 → 45분을 뺀 시각의 HH30."""
    base = now - timedelta(minutes=45)
    return base.strftime("%Y%m%d"), base.strftime("%H") + "30"


def _kma_request(operation: str, base_date: str, base_time: str, key: str) -> list:
    """기상청 VilageFcstInfoService_2.0 호출 후 item 목록을 반환한다."""
    params = {
        "serviceKey": key,
        "pageNo": 1,
        "numOfRows": 100,
        "dataType": "JSON",
        "base_date": base_date,
        "base_time": base_time,
        "nx": KMA_NX,
        "ny": KMA_NY,
    }
    resp = requests.get(f"{KMA_BASE_URL}/{operation}", params=params, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    try:
        payload = resp.json()
    except ValueError as exc:
        raise RuntimeError(f"{operation} 응답이 JSON이 아닙니다") from exc

    # response -> header / body -> items -> item 구조를 단계별로 확인한다.
    response = payload.get("response") if isinstance(payload, dict) else None
    if not isinstance(response, dict):
        raise RuntimeError(f"{operation} 응답에 'response' 노드가 없습니다")

    header = response.get("header")
    if not isinstance(header, dict):
        raise RuntimeError(f"{operation} 응답에 'header' 노드가 없습니다")
    if header.get("resultCode") != "00":
        raise RuntimeError(f"{operation} 오류 {header.get('resultCode')}: {header.get('resultMsg')}")

    body = response.get("body")
    items = body.get("items") if isinstance(body, dict) else None
    if not isinstance(items, dict):
        return []  # 조회 결과가 없는 정상 응답
    item = items.get("item", [])
    if isinstance(item, dict):
        return [item]
    return item if isinstance(item, list) else []


def fetch_kma_ultra_short() -> WeatherResponse:
    """
    기상청 초단기실황으로 현재 기온·습도·풍속·강수형태를 가져오고,
    초단기예보(SKY)로 하늘상태를 보완한다. 키가 없거나 실패하면 예외를 던진다.
    """
    key = get_kma_service_key()
    if not key:
        raise RuntimeError("KMA_SERVICE_KEY 환경변수 미설정")

    now = datetime.now(KST)
    ncst_date, ncst_time = ultra_ncst_base(now)
    obs = {it["category"]: it["obsrValue"]
           for it in _kma_request("getUltraSrtNcst", ncst_date, ncst_time, key)}
    if "T1H" not in obs:
        raise RuntimeError("초단기실황 응답에 기온(T1H)이 없습니다")

    pty = int(float(obs.get("PTY", 0)))

    # 하늘상태: 초단기예보의 가장 가까운 시각 SKY 값 (실패해도 실황만으로 응답)
    sky_label = None
    try:
        fc_date, fc_time = ultra_fcst_base(now)
        sky_items = sorted(
            (it for it in _kma_request("getUltraSrtFcst", fc_date, fc_time, key)
             if it["category"] == "SKY"),
            key=lambda it: (it["fcstDate"], it["fcstTime"]),
        )
        if sky_items:
            sky_label = KMA_SKY_CONDITIONS.get(int(float(sky_items[0]["fcstValue"])))
    except Exception as exc:
        print(f"[weather] 하늘상태(SKY) 조회 실패: {mask_secret(exc)}")

    condition = KMA_PTY_CONDITIONS.get(pty, "강수") if pty > 0 else (sky_label or "강수 없음")

    return WeatherResponse(
        city=CITY_NAME,
        temperature=float(obs["T1H"]),
        condition=condition,
        humidity=float(obs["REH"]) if "REH" in obs else None,
        wind_speed=float(obs["WSD"]) if "WSD" in obs else None,
        source=SOURCE_NAME,
        updated_at=f"{ncst_date[:4]}-{ncst_date[4:6]}-{ncst_date[6:]}T{ncst_time[:2]}:00",
    )


def fallback_weather() -> WeatherResponse:
    """KMA 호출이 실패했을 때 쓰는 응답(temperature=None, DB에 적재되지 않음)."""
    now = datetime.now(KST)
    return WeatherResponse(
        city=CITY_NAME,
        temperature=None,
        condition="데이터 없음",
        humidity=None,
        wind_speed=None,
        source=SOURCE_NAME,
        updated_at=now.strftime("%Y-%m-%dT%H:%M"),
    )


_cache: dict = {"at": 0.0, "data": None}


def get_weather() -> Tuple[WeatherResponse, bool]:
    """
    KMA 초단기실황을 조회하고 결과를 짧게 캐시한다. 실패하면 fallback 응답을 쓴다.
    반환값: (날씨 데이터, 캐시에서 왔는지 여부)
    """
    now = time.time()
    if _cache["data"] is not None and now - _cache["at"] < CACHE_TTL_SEC:
        return _cache["data"], True

    try:
        result = fetch_kma_ultra_short()
    except Exception as exc:  # 키 미설정·네트워크·파싱 오류 모두 fallback
        print(f"[weather] KMA 조회 실패: {mask_secret(exc)}")
        result = fallback_weather()

    _cache.update(at=now, data=result)
    return result, False
