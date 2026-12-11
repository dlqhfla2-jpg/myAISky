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
    $('trend-note').textContent = `최근 ${points.length}개 · 최저 ${min.toFixed(1)}° / 최고 ${max.toFixed(1)}°`;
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

  async function loadStoredTrend() {
    try {
      const res = await fetch('/api/logs?limit=12', { cache: 'no-store' });
      if (!res.ok) return;
      const rows = await res.json();
      // 최신순으로 오므로 시간 오름차순으로 뒤집는다
      const points = rows.reverse().map(r => ({ time: r.timestamp, temperature: r.temperature }));
      drawTrend(points, 'DB 적재 기록');
    } catch (e) {
      // 추세 차트는 부가 정보이므로 실패해도 무시한다
    }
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
      if (!d.hourly_trend || d.hourly_trend.length === 0) {
        await loadStoredTrend();   // 기상청 실황은 시간별 값이 없으므로 DB 적재 기록으로 추세를 그린다
      }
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
