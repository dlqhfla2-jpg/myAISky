"""
myAISky - AI Weather & Agent Monitoring Dashboard
1교시 FastAPI 미니 백엔드

- GET /            : 대시보드 HTML (배경: images/sky.jpg)
- GET /api/weather : 현재 기상 데이터 JSON
- 날씨 소스 우선순위: 기상청 초단기실황(KMA_SERVICE_KEY 설정 시) -> Open-Meteo(키 불필요) -> 샘플 데이터
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

import requests
import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# 설정
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent          # 실행 위치와 무관하게 고정
IMAGES_DIR = BASE_DIR / "images"
KST = timezone(timedelta(hours=9))

CITY_NAME = "서울"
LAT, LON = 37.5665, 126.9780
KMA_NX, KMA_NY = 60, 127                             # 기상청 격자 좌표(서울)
KMA_SERVICE_KEY = os.getenv("KMA_SERVICE_KEY", "")   # 공공데이터포털 "Decoding" 인증키 권장

REQUEST_TIMEOUT = 5          # 외부 API 타임아웃(초)
CACHE_TTL_SEC = 60           # 외부 호출 결과 캐시(초)

app = FastAPI(title="myAISky", version="0.1.0")
if IMAGES_DIR.is_dir():
    app.mount("/images", StaticFiles(directory=IMAGES_DIR), name="images")


# ---------------------------------------------------------------------------
# 응답 모델
# ---------------------------------------------------------------------------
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
    hourly_trend: List[TrendPoint] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 코드표
# ---------------------------------------------------------------------------
# Open-Meteo(WMO) weather_code -> 한국어 상태
WMO_CONDITIONS = {
    0: "맑음", 1: "대체로 맑음", 2: "구름 조금", 3: "흐림",
    45: "안개", 48: "짙은 안개",
    51: "약한 이슬비", 53: "이슬비", 55: "강한 이슬비",
    56: "약한 어는 이슬비", 57: "강한 어는 이슬비",
    61: "약한 비", 63: "비", 65: "강한 비",
    66: "약한 어는 비", 67: "강한 어는 비",
    71: "약한 눈", 73: "눈", 75: "강한 눈", 77: "싸락눈",
    80: "약한 소나기", 81: "소나기", 82: "강한 소나기",
    85: "약한 눈보라", 86: "강한 눈보라",
    95: "뇌우", 96: "우박 동반 뇌우", 99: "강한 우박 뇌우",
}

# 기상청 초단기실황 PTY(강수형태) -> 한국어 상태
KMA_PTY_CONDITIONS = {
    0: "강수 없음", 1: "비", 2: "비/눈", 3: "눈",
    5: "빗방울", 6: "빗방울/눈날림", 7: "눈날림",
}


# ---------------------------------------------------------------------------
# 날씨 데이터 수집
# ---------------------------------------------------------------------------
def fetch_kma_ultra_short() -> WeatherResponse:
    """기상청 초단기실황 조회 (getUltraSrtNcst). 키가 없으면 예외를 던진다."""
    if not KMA_SERVICE_KEY:
        raise RuntimeError("KMA_SERVICE_KEY 미설정")

    # 초단기실황은 매시 정각 기준이며 약 40분 뒤부터 제공되므로 40분을 뺀 시각의 정시를 사용
    base = datetime.now(KST) - timedelta(minutes=40)
    base_date, base_time = base.strftime("%Y%m%d"), base.strftime("%H00")

    url = "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getUltraSrtNcst"
    params = {
        "serviceKey": KMA_SERVICE_KEY,
        "pageNo": 1,
        "numOfRows": 10,
        "dataType": "JSON",
        "base_date": base_date,
        "base_time": base_time,
        "nx": KMA_NX,
        "ny": KMA_NY,
    }
    resp = requests.get(url, params=params, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    body = resp.json()["response"]
    if body["header"]["resultCode"] != "00":
        raise RuntimeError(f"기상청 API 오류: {body['header']['resultMsg']}")

    items = {it["category"]: it["obsrValue"] for it in body["body"]["items"]["item"]}
    pty = int(float(items.get("PTY", 0)))

    return WeatherResponse(
        city=CITY_NAME,
        temperature=float(items["T1H"]),
        condition=KMA_PTY_CONDITIONS.get(pty, "알 수 없음"),
        humidity=float(items["REH"]),
        wind_speed=float(items["WSD"]),
        source="기상청 초단기실황",
        updated_at=f"{base_date} {base_time}",
        hourly_trend=[],   # 시간별 추세는 Open-Meteo에서 보완하지 않음(초안)
    )


def fetch_open_meteo() -> WeatherResponse:
    """Open-Meteo 현재 날씨 + 시간별 기온 (키 불필요)."""
    params = {
        "latitude": LAT,
        "longitude": LON,
        "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code",
        "hourly": "temperature_2m",
        "timezone": "Asia/Seoul",
        "forecast_days": 2,
    }
    resp = requests.get("https://api.open-meteo.com/v1/forecast",
                        params=params, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()

    cur = data["current"]
    now_iso = cur["time"]                      # 예: "2026-12-11T13:00"
    times = data["hourly"]["time"]
    temps = data["hourly"]["temperature_2m"]
    start = times.index(now_iso) if now_iso in times else 0
    trend = [
        TrendPoint(time=t, temperature=v)
        for t, v in zip(times[start:start + 12], temps[start:start + 12])
        if v is not None
    ]

    return WeatherResponse(
        city=CITY_NAME,
        temperature=cur["temperature_2m"],
        condition=WMO_CONDITIONS.get(cur["weather_code"], "알 수 없음"),
        humidity=cur["relative_humidity_2m"],
        wind_speed=cur["wind_speed_10m"],
        source="Open-Meteo",
        updated_at=now_iso,
        hourly_trend=trend,
    )


def fallback_weather() -> WeatherResponse:
    """외부 API가 모두 실패했을 때 쓰는 샘플 데이터."""
    now = datetime.now(KST)
    return WeatherResponse(
        city=CITY_NAME,
        temperature=None,
        condition="데이터 없음",
        humidity=None,
        wind_speed=None,
        source="fallback (외부 API 응답 없음)",
        updated_at=now.strftime("%Y-%m-%dT%H:%M"),
        hourly_trend=[],
    )


_cache: dict = {"at": 0.0, "data": None}


def fetch_weather() -> WeatherResponse:
    """KMA -> Open-Meteo -> fallback 순으로 시도하고 결과를 짧게 캐시한다."""
    now = time.time()
    if _cache["data"] is not None and now - _cache["at"] < CACHE_TTL_SEC:
        return _cache["data"]

    result: Optional[WeatherResponse] = None
    for fetcher in (fetch_kma_ultra_short, fetch_open_meteo):
        try:
            result = fetcher()
            break
        except Exception as exc:  # 네트워크/파싱/설정 오류 모두 폴백
            print(f"[weather] {fetcher.__name__} 실패: {exc}")

    if result is None:
        result = fallback_weather()

    _cache.update(at=now, data=result)
    return result


# ---------------------------------------------------------------------------
# 라우트
# ---------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return DASHBOARD_HTML


@app.get("/api/weather", response_model=WeatherResponse)
def api_weather() -> WeatherResponse:
    return fetch_weather()


# ---------------------------------------------------------------------------
# 대시보드 HTML (배경: /images/sky.jpg, 크림색 컨테이너, 다크 차콜 로그 패널)
# ---------------------------------------------------------------------------
DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>myAISky · AI Weather & Agent Monitoring Dashboard</title>
<style>
  :root {
    --cream: #F8F5EE;
    --cream-glass: rgba(248, 245, 238, 0.92);
    --ink: #2B2D31;
    --muted: #7A7468;
    --accent: #C98B4B;
    --ok: #3FBF7F;
    --charcoal: #22242A;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; }
  body {
    min-height: 100vh;
    font-family: "Segoe UI", "Malgun Gothic", "Apple SD Gothic Neo", system-ui, sans-serif;
    color: var(--ink);
    background-color: #9FB8C9;
    background-image: url('/images/sky.jpg');
    background-size: cover;
    background-position: center bottom;   /* 에펠탑(왼쪽)·빅벤(오른쪽) 받침이 보이도록 하단 기준 */
    background-repeat: no-repeat;
    background-attachment: fixed;
  }
  /* 가로가 좁은 화면(16:9보다 세로가 긴 화면)에서는 cover 시 양쪽 랜드마크가 잘리므로
     이미지 전체 폭을 맞추고 위쪽 빈 공간은 하늘색으로 채움 */
  @media (max-aspect-ratio: 16/9) {
    body {
      background-color: #EEF3F8;
      background-size: 100% auto;
      background-position: center bottom;
    }
  }
  .wrap {
    /* 좌우 여백을 넓게 두어 양쪽 랜드마크(에펠탑·빅벤)가 가려지지 않도록 폭을 제한 */
    max-width: min(760px, 58vw);
    margin: 40px auto;
    padding: 28px 32px 32px;
    background: var(--cream-glass);
    border-radius: 24px;
    box-shadow: 0 24px 60px rgba(15, 30, 50, 0.28);
  }
  header {
    display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 16px;
    padding-bottom: 18px; margin-bottom: 24px;
    border-bottom: 1px solid rgba(43, 45, 49, 0.12);
  }
  h1 { margin: 0; font-size: 34px; letter-spacing: -0.5px; }
  .subtitle { margin: 4px 0 0; color: var(--muted); font-size: 15px; }
  .badge {
    display: inline-flex; align-items: center; gap: 8px;
    padding: 8px 14px; border-radius: 999px;
    background: #E6F5EC; color: #1E7A4C; font-weight: 600; font-size: 14px;
  }
  .dot {
    width: 9px; height: 9px; border-radius: 50%; background: var(--ok);
    animation: pulse 2s infinite;
  }
  @keyframes pulse {
    0% { box-shadow: 0 0 0 0 rgba(63, 191, 127, 0.6); }
    70% { box-shadow: 0 0 0 10px rgba(63, 191, 127, 0); }
    100% { box-shadow: 0 0 0 0 rgba(63, 191, 127, 0); }
  }
  .card {
    background: #FFFFFF; border-radius: 18px; padding: 18px 20px;
    box-shadow: 0 6px 20px rgba(43, 45, 49, 0.08);
  }
  .card h2 { margin: 0 0 14px; font-size: 17px; }
  .stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; margin-bottom: 24px; }
  .stat .label { font-size: 13px; color: var(--muted); }
  .stat .value { font-size: 28px; font-weight: 700; margin-top: 6px; }
  .main { display: grid; grid-template-columns: 1.4fr 1fr; gap: 20px; margin-bottom: 24px; }
  .chart { width: 100%; height: 200px; display: block; }
  .chart-note { font-size: 12px; color: var(--muted); margin-top: 6px; }
  .details { display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px; margin-top: 14px; }
  .details div { background: #F4F1EA; border-radius: 12px; padding: 10px 12px; font-size: 14px; }
  .details small { display: block; color: var(--muted); font-size: 12px; }
  .analysis { margin-top: 12px; font-size: 14px; color: var(--ink); }
  .log-panel {
    background: var(--charcoal); color: #D9DCE3; border-radius: 18px; padding: 18px 20px;
    box-shadow: 0 6px 20px rgba(0, 0, 0, 0.25);
  }
  .log-panel h2 { color: #F2F3F5; margin: 0 0 14px; font-size: 17px; }
  .log-list {
    max-height: 340px; overflow-y: auto;
    font-family: Consolas, "Courier New", monospace; font-size: 13px; line-height: 1.7;
  }
  .ts { color: #7D8594; }
  .lv-info { color: #D9DCE3; }
  .lv-ok { color: #6FE3A6; }
  .lv-warn { color: #F5C86B; }
  .lv-agent { color: #8EC5FF; }
  .control { margin-bottom: 8px; }
  .control-row { display: flex; gap: 12px; flex-wrap: wrap; align-items: center; }
  button {
    font: inherit; font-weight: 600; cursor: pointer;
    padding: 10px 18px; border-radius: 12px; border: 0;
    transition: transform 0.1s ease, opacity 0.2s ease;
  }
  button:active { transform: scale(0.98); }
  button:disabled { opacity: 0.5; cursor: not-allowed; }
  .btn-primary { background: var(--accent); color: #fff; }
  .btn-ghost { background: #F1ECE2; color: var(--ink); }
  #status { margin-left: auto; font-size: 13px; color: var(--muted); }
  footer { text-align: center; font-size: 12px; color: var(--muted); margin-top: 18px; }
  @media (max-width: 1100px) {
    .stats { grid-template-columns: repeat(2, 1fr); }
    .main { grid-template-columns: 1fr; }
  }
  @media (max-width: 700px) {
    .wrap { max-width: none; margin: 16px; padding: 20px; }
  }
  @media (max-width: 520px) {
    .stats { grid-template-columns: 1fr; }
    h1 { font-size: 28px; }
  }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>myAISky</h1>
      <p class="subtitle">AI Weather &amp; Agent Monitoring Dashboard</p>
    </div>
    <span class="badge"><span class="dot"></span>24/7 Sandbox Active</span>
  </header>

  <section class="stats">
    <div class="card stat"><div class="label">현재 기온</div><div class="value" id="st-temp">--</div></div>
    <div class="card stat"><div class="label">습도</div><div class="value" id="st-hum">--</div></div>
    <div class="card stat"><div class="label">풍속</div><div class="value" id="st-wind">--</div></div>
    <div class="card stat"><div class="label">하늘 상태</div><div class="value" id="st-cond">--</div></div>
  </section>

  <section class="main">
    <div class="card">
      <h2>실시간 기상 데이터 분석 · 온도 트렌드</h2>
      <svg id="trend" class="chart" viewBox="0 0 600 200" role="img" aria-label="시간별 기온 추이"></svg>
      <p class="chart-note" id="trend-note">데이터를 불러오는 중…</p>
      <div class="details">
        <div><small>도시</small><span id="d-city">--</span></div>
        <div><small>데이터 소스</small><span id="d-source">--</span></div>
        <div><small>관측 기준</small><span id="d-updated">--</span></div>
        <div><small>분석</small><span id="analysis">--</span></div>
      </div>
    </div>

    <div class="log-panel">
      <h2>AI 에이전트 실시간 로그</h2>
      <div class="log-list" id="logs">
        <div><span class="ts">[시스템]</span> <span class="lv-info">에이전트 로그 스트림 대기 중</span></div>
        <div><span class="ts">[샘플]</span> <span class="lv-agent">monitor-agent: 센서 헬스체크 정상</span></div>
      </div>
    </div>
  </section>

  <section class="card control">
    <h2>Manual Control Panel</h2>
    <div class="control-row">
      <button class="btn-primary" id="btn-sync">데이터 동기화</button>
      <button class="btn-ghost" id="btn-report">리포트 생성</button>
      <span id="status">대기 중</span>
    </div>
  </section>

  <footer>myAISky v0.1.0 · 1교시 백엔드 (FastAPI)</footer>
</div>

<script>
  const $ = (id) => document.getElementById(id);
  const AUTO_REFRESH_MS = 5 * 60 * 1000;
  let lastData = null;

  const fmt = (v, unit, digits = 1) =>
    (v === null || v === undefined) ? '--' : Number(v).toFixed(digits) + unit;
  const nowTime = () => new Date().toLocaleTimeString('ko-KR', { hour12: false });

  function log(msg, level = 'info') {
    const row = document.createElement('div');
    const ts = document.createElement('span');
    ts.className = 'ts';
    ts.textContent = '[' + nowTime() + '] ';
    const body = document.createElement('span');
    body.className = 'lv-' + level;
    body.textContent = msg;
    row.append(ts, body);
    $('logs').prepend(row);
  }

  function setStatus(text) { $('status').textContent = text; }

  function setBusy(busy) {
    $('btn-sync').disabled = busy;
    $('btn-report').disabled = busy;
  }

  function analyze(d) {
    if (d.temperature === null || d.temperature === undefined) return '관측값이 없습니다.';
    const parts = [];
    if (d.temperature >= 30) parts.push('폭염 주의: 수분 섭취와 실외 활동 자제');
    else if (d.temperature <= 0) parts.push('영하권: 빙판길 주의');
    else parts.push('쾌적한 기온대');
    if (d.humidity >= 80) parts.push('습도 높음');
    if (d.wind_speed >= 7) parts.push('바람 강함');
    return parts.join(' · ');
  }

  function drawTrend(points, source) {
    const svg = $('trend');
    if (!points.length) {
      svg.innerHTML = '';
      $('trend-note').textContent = '시간별 트렌드 데이터가 없습니다 (소스: ' + source + ').';
      return;
    }
    const W = 600, H = 200, P = 28;
    const temps = points.map(p => p.temperature);
    const min = Math.min(...temps), max = Math.max(...temps);
    const span = (max - min) || 1;
    const x = (i) => P + i * (W - 2 * P) / Math.max(points.length - 1, 1);
    const y = (t) => H - P - (t - min) / span * (H - 2 * P);

    const line = points.map((p, i) => x(i).toFixed(1) + ',' + y(p.temperature).toFixed(1)).join(' ');
    const dots = points.map((p, i) =>
      `<circle cx="${x(i).toFixed(1)}" cy="${y(p.temperature).toFixed(1)}" r="3.5" fill="#C98B4B"/>`
    ).join('');
    const values = points.map((p, i) =>
      i % 2 === 0
        ? `<text x="${x(i).toFixed(1)}" y="${(y(p.temperature) - 9).toFixed(1)}" font-size="11" fill="#2B2D31" text-anchor="middle">${Math.round(p.temperature)}°</text>`
        : ''
    ).join('');
    const labels = points.map((p, i) =>
      i % 2 === 0
        ? `<text x="${x(i).toFixed(1)}" y="${H - 6}" font-size="11" fill="#7A7468" text-anchor="middle">${p.time.slice(11, 16)}</text>`
        : ''
    ).join('');

    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.innerHTML = `<polyline points="${line}" fill="none" stroke="#C98B4B" stroke-width="3" stroke-linejoin="round"/>` + dots + values + labels;
    $('trend-note').textContent = `최근 ${points.length}시간 · 최저 ${min.toFixed(1)}° / 최고 ${max.toFixed(1)}°`;
  }

  function render(d) {
    $('st-temp').textContent = fmt(d.temperature, '°C');
    $('st-hum').textContent = fmt(d.humidity, '%', 0);
    $('st-wind').textContent = fmt(d.wind_speed, ' m/s');
    $('st-cond').textContent = d.condition || '--';
    $('d-city').textContent = d.city;
    $('d-source').textContent = d.source;
    $('d-updated').textContent = d.updated_at;
    $('analysis').textContent = analyze(d);
    drawTrend(d.hourly_trend || [], d.source);
  }

  async function syncWeather() {
    setBusy(true);
    setStatus('동기화 중…');
    log('[AGENT:sync] /api/weather 요청', 'agent');
    try {
      const res = await fetch('/api/weather', { cache: 'no-store' });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const d = await res.json();
      lastData = d;
      render(d);
      log(`[AGENT:sync] ${d.city} ${fmt(d.temperature, '°C')} · ${d.condition} (${d.source})`, 'ok');
      setStatus('마지막 동기화 ' + nowTime());
    } catch (e) {
      log('[AGENT:sync] 실패: ' + e.message, 'warn');
      setStatus('동기화 실패');
    } finally {
      setBusy(false);
    }
  }

  function generateReport() {
    if (!lastData) {
      log('[AGENT:report] 데이터가 없습니다. 먼저 데이터 동기화를 실행하세요.', 'warn');
      return;
    }
    const d = lastData;
    log('[AGENT:report] 리포트 초안 생성 시작', 'agent');
    log(`[AGENT:report] ${d.city} · ${fmt(d.temperature, '°C')} · 습도 ${fmt(d.humidity, '%', 0)} · 풍속 ${fmt(d.wind_speed, ' m/s')} · ${analyze(d)}`, 'ok');
    setStatus('리포트 초안 완료 (로그 확인)');
  }

  $('btn-sync').addEventListener('click', syncWeather);
  $('btn-report').addEventListener('click', generateReport);
  log('[SYSTEM] 대시보드 초기화 완료', 'info');
  syncWeather();
  setInterval(syncWeather, AUTO_REFRESH_MS);
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# 실행
# ---------------------------------------------------------------------------
def print_run_guide(host: str, port: int) -> None:
    print("=" * 60)
    print(" myAISky 실행 안내")
    print("=" * 60)
    print(" 1) 의존성 설치")
    print("    pip install -r requirements.txt")
    print()
    print(" 2) 서버 실행 (로컬 PC)")
    print("    uvicorn app:app --reload --host 127.0.0.1 --port 8000")
    print()
    print(" 3) 샌드박스 / 외부 접속 허용")
    print("    uvicorn app:app --host 0.0.0.0 --port 8000")
    print()
    print(" 4) (선택) 기상청 API 사용 시 인증키 설정")
    print('    PowerShell: $env:KMA_SERVICE_KEY = "발급받은_디코딩_키"')
    print('    bash:       export KMA_SERVICE_KEY="발급받은_디코딩_키"')
    print()
    print(f" -> 대시보드: http://{host}:{port}/")
    print(f" -> API     : http://{host}:{port}/api/weather")
    print("=" * 60)


if __name__ == "__main__":
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    print_run_guide(host, port)
    uvicorn.run(app, host=host, port=port)
