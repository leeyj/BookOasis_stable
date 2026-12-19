// tts_player.js - 듣기 화면(/listen).
// 본문 전체를 스크롤로 보여 주고 지금 읽는 조각을 강조한다. 페이지 모드는 없다.
// 생성/재생 엔진(생성 대기열 + AheadPlanner, <audio> 하나로 src 교체, 예상 밖 일시정지 자동 재개,
// mediaSession, 조각 안 오프셋 이어 듣기, 위치 서버 동기화)은 실폰에서 검증된 실험 페이지
// (templates/experimental_tts.html)와 같은 동작을 그대로 옮겼다. 진단 정보는 LOG 오버레이로 뺐다.
// 화면 문구는 i18n(static/i18n/*.json의 tts.*)으로, LOG 오버레이의 진단 로그는 개발용이라 영어로 쓴다(로그 영어 통일).
import { ort, loadCfgs, loadTextProcessor, loadVoiceStyle, TextToSpeech, writeWavFile } from '/static/lib/supertonic/st_helper.js';
import {
  MODEL_BASE, MODEL_FALLBACK_BASE, MODEL_REVISION, ONNX_MODELS, VOICES, modelUrl, htmlToText, segmentForTts, pieceAtOffset,
  resumableFetch, speakableText, paragraphRuns, isNearSilent, MIN_ALONE_CHARS, listenProgress, positionKey, lastChapterKey, loadResume, savePosition, AheadPlanner,
  pieceKey, MAX_PIECE_CHARS,
  PHONON_LIB_URL, PHONON_VOICES, PHONON_DEFAULT_VOICE, phononModelSpec, phononModelUrl, phononText,
} from '/static/js/tts/tts_core.js';
import { loadHanjaReadings as loadSharedHanja, fetchEpubChapterText, isFillerSegments, submitPregen } from '/static/js/tts/tts_pregen_client.js';
import { makeAnchor, resolveOffset, chunkStarts } from '/static/js/viewer/text_position_utils.js';
import { chunkText } from '/static/js/viewer/txt_text_utils.js';

const $ = (id) => document.getElementById(id);
const t = (key, vars = {}) => window.i18n?.t(`tts.${key}`, vars) ?? key;
const params = new URLSearchParams(location.search);
const bookId = params.get('book_id');
// 도서 메뉴/상세/뷰어의 "듣기"로 열면 autoplay=1 — 준비되는 대로 바로 재생을 시도한다.
// 새로고침 때 다시 자동재생되지 않도록 주소에서는 지운다.
let autoplayWanted = params.get('autoplay') === '1';
if (autoplayWanted) {
  params.delete('autoplay');
  try { history.replaceState(null, '', `${location.pathname}?${params}`); } catch (e) { /* 무시 */ }
}
const dbType = params.get('db_type') || 'general';
// 듣기 엔진은 서버가 정한다: 관리자 설정 TTS_ENGINE (기본 'phonon', 또는 Supertonic 3).
// Phonon을 못 불러오면 이 화면에서만 Supertonic으로 돌아간다(switchToSupertonic).
let engine = document.body.dataset.engine === 'phonon' ? 'phonon' : 'supertonic';
const isPhonon = () => engine === 'phonon';
const engineVoices = () => (isPhonon() ? PHONON_VOICES.map(([v]) => v) : VOICES);
const PHONON_TOTAL_BYTES = 75_000_000; // model.q8.gguf 74.5MB + 설정·토크나이저·목소리 몇백 KB
const PHONON_CACHE_NAME = 'phonon-tts-v1'; // static/lib/phonon-tts/fetch.js CACHE_NAME
const CACHE_NAME = `bo-tts-supertonic3-${MODEL_REVISION.slice(0, 8)}`;
const TOTAL_MODEL_BYTES = 398_000_000;
const SPEEDS = [0.9, 1.05, 1.2, 1.4];
// 2(빠름)는 뭉개져서 들을 수 없는 수준이라 뺐다(2026-09-27)
const STEPS = [[4, 'quality_normal'], [8, 'quality_best']];
const WASM_MAX_STEPS = 4;
const FONT_SIZES = [16, 18, 19, 21, 24];
const THEMES = [['dark', 'theme_dark'], ['light', 'theme_light'], ['sepia', 'theme_sepia']];
const UI_KEY = 'bo-tts-player-ui';
const PARAS_PER_BLOCK = 60;
const storage = (() => { try { return window.localStorage; } catch (e) { return null; } })();
const t0 = performance.now();

// ---- 로그 (LOG 오버레이) ----
function log(msg) {
  const line = `[${((performance.now() - t0) / 1000).toFixed(1)}s] ${msg}`;
  const el = $('log');
  el.textContent += line + '\n';
  if (!$('devOverlay').hidden) el.scrollTop = 1e9;
}
function kv(el, obj) {
  el.replaceChildren(...Object.entries(obj).flatMap(([k, v]) => {
    const dt = document.createElement('dt'); dt.textContent = k;
    const dd = document.createElement('dd'); dd.textContent = v;
    return [dt, dd];
  }));
}
let toastTimer = null;
function toast(msg) {
  const el = $('toast');
  el.textContent = msg; el.hidden = false; el.style.opacity = '1';
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.style.opacity = '0'; setTimeout(() => { el.hidden = true; }, 300); }, 2600);
}

// ---- 화면 설정 (기기별) ----
const ui = (() => {
  const d = { fontSize: 19, theme: 'dark', follow: true };
  try { return { ...d, ...JSON.parse(storage?.getItem(UI_KEY) || '{}') }; } catch (e) { return d; }
})();
function saveUi() { try { storage?.setItem(UI_KEY, JSON.stringify(ui)); } catch (e) { /* 무시 */ } }
function applyUi() {
  document.documentElement.dataset.theme = ui.theme;
  document.documentElement.style.setProperty('--font-size', `${ui.fontSize}px`);
  document.querySelector('meta[name=theme-color]').content = getComputedStyle(document.documentElement).getPropertyValue('--bg').trim();
  $('followToggle').checked = ui.follow;
}

// ---- 상태 ----
const book = { title: '', format: '', chapters: [], chapter: 0 };
const planner = new AheadPlanner({ targetSec: 300, maxPieces: 60 });
const S = {
  tts: null, style: null, styleVoice: null,
  pieces: [], cur: 0, genNext: 0, clips: new Map(),
  token: 0, active: false, waiting: false, stallStart: null, stalls: 0, playedInRun: false, userPaused: false, resumeTries: 0, pendingOffset: 0,
  text: '', segments: [], sync: null, syncApplied: false,
  genSec: 0, audioSec: 0, loading: false,
  // 서버 미리 만들기: 현재 챕터·설정에서 서버에 있는 조각 {index → {url, sec}}
  server: new Map(), serverReady: Promise.resolve(), genNeedsModel: false,
};
const PREGEN_ENABLED = document.body.dataset.pregen === '1';
// 기본 음질은 보통(4): 좋음(8)과 차이를 거의 못 느끼는데 생성은 두 배 빠르다(2026-09-27). tts_pregen_client.js 기본값과 같아야 한다
const settings = { voice: isPhonon() ? PHONON_DEFAULT_VOICE : 'F1', steps: 4, speed: 1.05 };
let wake = null;
const wakeGenerator = () => { if (wake) { const w = wake; wake = null; w(); } };
// iOS는 WebGPU로 생성하면 화면이 꺼지는 즉시 멈추고, 켜 둬도 한동안 뒤 생성이 응답 없이 멈춘다.
// WASM은 화면이 꺼져도 계속 생성되고 품질도 문제없었다(2026-09-27 iPad mini 실측) — 자동일 때 iOS는 WASM.
const IS_IOS = /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);

// 같은 ORT 세션에 추론이 겹치지 않도록 한 번에 하나씩만 돌린다 (위치 이동 직후 이전 루프가 아직 끝나지 않았을 때)
let inferChain = Promise.resolve();
function inferExclusive(fn) {
  const run = inferChain.then(fn, fn);
  inferChain = run.catch(() => {});
  return run;
}

// ---- 환경 ----
async function detectEnv() {
  let webgpu = 'none';
  if (navigator.gpu) {
    try {
      const a = await navigator.gpu.requestAdapter();
      webgpu = a ? `yes${a.info?.vendor ? ` (${a.info.vendor} ${a.info.architecture || ''})` : ''}` : 'no adapter';
    } catch (e) { webgpu = 'error: ' + e.message; }
  }
  const threads = self.crossOriginIsolated ? Math.min(4, navigator.hardwareConcurrency || 1) : 1;
  ort.env.wasm.wasmPaths = '/tts/ort/';
  ort.env.wasm.numThreads = threads;
  if (!self.isSecureContext) $('insecure').hidden = false;
  kv($('env'), {
    'HTTPS': self.isSecureContext ? 'yes' : 'no',
    'Cross-origin isolated': self.crossOriginIsolated ? `yes (WASM ${threads} threads)` : 'no (WASM 1 thread)',
    'WebGPU': webgpu,
    'Model cache': 'caches' in self ? 'available' : 'unavailable',
  });
  return webgpu.startsWith('yes');
}

// ---- 도서 ----
async function getJson(url) {
  const res = await fetch(url, { credentials: 'same-origin' });
  if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
  return res.json();
}

async function loadBookInfo() {
  const info = await getJson(`/api/media/books/${encodeURIComponent(bookId)}/reader-info?type=${encodeURIComponent(dbType)}`);
  if (!info.success) throw new Error(info.error || t('book_info_failed'));
  book.title = info.book.title;
  book.format = String(info.book.file_format || '').toLowerCase();
  $('bookTitle').textContent = book.title;
  document.title = `${t('page_title')} · ${book.title}`;
  if (book.format === 'epub') {
    const meta = await getJson(`/api/media/epub/meta?db_type=${encodeURIComponent(dbType)}&book_id=${encodeURIComponent(bookId)}`);
    const titles = new Map();
    for (const t of meta.toc || []) if (!titles.has(t.chapter_idx)) titles.set(t.chapter_idx, t.title);
    book.chapters = Array.from({ length: meta.total_chapters || 0 }, (_, i) => titles.get(i) || t('chapter_fallback', { n: i + 1 }));
    $('chapterBtn').hidden = false; $('chapterBtn').disabled = false; $('autoNextField').hidden = false;
    let last = 0;
    try { last = Number(storage?.getItem(lastChapterKey(dbType, bookId))) || 0; } catch (e) { last = 0; }
    const synced = syncChapter();
    if (synced !== null) last = synced;
    book.chapter = Math.min(Math.max(0, last), Math.max(0, book.chapters.length - 1));
  } else if (book.format !== 'txt') {
    throw new Error(t('only_txt_epub', { format: book.format.toUpperCase() }));
  }
}

function fetchChapterText(idx) {
  return fetchEpubChapterText(dbType, bookId, idx);
}

async function loadText() {
  let text;
  let segments;
  if (book.format === 'epub') {
    // 표지·삽화처럼 그림만 있는 항목(앞쪽에 여러 장 이어지는 경우가 많다)은 읽을 글자가 없으므로
    // 글자가 있는 다음 항목까지 건너뛴다. 뒤로는 가지 않는다. 제목 한 줄뿐인 속표지("화산파 천재검귀 6권")도 같이 건너뛴다 —
    // 앞뒤로 묶을 문장이 없어 엔진이 단독으로 받게 되는데, 짧은 단독 텍스트는 잘 빠지거나 튄다.
    const isFiller = isFillerSegments;
    const from = book.chapter;
    text = await fetchChapterText(book.chapter);
    segments = segmentForTts(text, MAX_PIECE_CHARS);
    while (isFiller(segments) && book.chapter + 1 < book.chapters.length) {
      book.chapter++;
      text = await fetchChapterText(book.chapter);
      segments = segmentForTts(text, MAX_PIECE_CHARS);
    }
    if (book.chapter !== from && !isFiller(segments)) {
      log(`Skipped items ${from + 1}-${book.chapter}: images or headings only`);
      toast(t('skipped_images'));
      S.syncApplied = true; // 동기화 위치는 건너뛴 항목 기준이라 새 항목에는 맞지 않는다
      try { storage?.setItem(lastChapterKey(dbType, bookId), String(book.chapter)); } catch (e) { /* 무시 */ }
    }
    $('chapterName').textContent = `${book.chapter + 1}. ${book.chapters[book.chapter] || ''}`;
  } else {
    const res = await fetch(`/api/media/txt?db_type=${encodeURIComponent(dbType)}&book_id=${encodeURIComponent(bookId)}`, { credentials: 'same-origin' });
    if (!res.ok) throw new Error(t('text_failed', { status: res.status }));
    text = await res.text();
    segments = segmentForTts(text, MAX_PIECE_CHARS);
  }
  S.text = text;
  S.segments = segments;
  S.pieces = S.segments.map((s) => s.text);
  const resume = loadResume(storage, positionKey(dbType, bookId, book.chapter), S.pieces.length);
  S.cur = resume.piece;
  S.pendingOffset = resume.offset;
  const synced = syncStartPiece(text);
  if (synced) {
    if (synced.piece !== S.cur) S.pendingOffset = 0;
    S.cur = synced.piece;
    if (synced.notice) toast(t(synced.notice));
  }
  $('seek').max = String(Math.max(0, S.pieces.length - 1));
  const at = S.cur || S.pendingOffset ? `, from piece ${S.cur + 1} at ${S.pendingOffset.toFixed(1)}s` : '';
  log(`Text ${text.length.toLocaleString()} chars → ${S.pieces.length.toLocaleString()} pieces${at}${synced ? ` (${synced.source})` : ''}`);
  renderText();
  renderNow({ instant: true });
  updateControls();
  refreshServerAudio();
}

// 모델이 준비됐거나, 모델 없이도 서버에 미리 만든 음성이 있으면 재생할 수 있다
function canPlay() {
  return S.pieces.length > 0 && (!!S.tts || S.server.size > 0);
}

function updateControls() {
  for (const id of ['playBtn', 'prevBtn', 'nextBtn', 'seek']) $(id).disabled = !canPlay();
}

// ---- 읽기↔듣기 위치 동기화 (/api/media/tts/position) ----
function syncChapter() {
  const st = S.sync;
  if (!st || S.syncApplied || book.format !== 'epub') return null;
  if (st.latest === 'read') return st.read.chapter_idx;
  if (st.latest === 'listen') return st.listen.chapter_idx;
  if (st.latest === 'legacy' && st.legacy.epub_index !== null && st.legacy.epub_index !== undefined) return st.legacy.epub_index;
  return null;
}

function syncStartPiece(text) {
  const st = S.sync;
  if (!st || S.syncApplied || !S.segments.length) return null;
  S.syncApplied = true;
  if (st.latest === 'read') {
    return { piece: pieceAtOffset(S.segments, resolveOffset(text, st.read)), notice: 'started_at_read', source: 'read position' };
  }
  if (st.latest === 'listen') {
    return { piece: pieceAtOffset(S.segments, resolveOffset(text, st.listen)), source: 'listen position' };
  }
  if (st.latest === 'legacy' && book.format === 'txt' && st.legacy.pages_read > 0) {
    const starts = chunkStarts(chunkText(text, 4000));
    const offset = starts[Math.min(starts.length - 1, st.legacy.pages_read - 1)] || 0;
    return { piece: pieceAtOffset(S.segments, offset), notice: 'started_at_read', source: 'read page' };
  }
  return null;
}

async function fetchSync() {
  try {
    const res = await fetch(`/api/media/tts/position?db_type=${encodeURIComponent(dbType)}&book_id=${encodeURIComponent(bookId)}&_ts=${Date.now()}`, { cache: 'no-store' });
    const data = res.ok ? await res.json() : null;
    S.sync = data && data.success ? data.state : null;
  } catch (e) { S.sync = null; }
  const saved = S.sync && S.sync.settings;
  if (saved) {
    // 다른 기기에서 쓰던 음성 설정을 이어받는다
    if (saved.voice && engineVoices().includes(saved.voice)) settings.voice = saved.voice;
    if (STEPS.some(([v]) => v === Number(saved.steps))) settings.steps = Number(saved.steps);
    if (saved.speed) settings.speed = Number(saved.speed);
  }
}

// 듣기 위치 서버 저장: 조각이 바뀔 때(10초 간격 제한) + 일시정지/화면 이탈 시 즉시
let lastListenReport = 0;
function reportListen(force = false, useBeacon = false, atEnd = false) {
  if (!S.segments || !S.segments.length || !S.playedInRun) return;
  const now = Date.now();
  if (!force && now - lastListenReport < 10_000) return;
  lastListenReport = now;
  const seg = S.segments[S.cur];
  if (!seg) return;
  const body = JSON.stringify({
    db_type: dbType, book_id: Number(bookId), kind: 'listen',
    chapter_idx: book.format === 'epub' ? book.chapter : 0,
    char_offset: seg.start, text_len: S.text.length, anchor: makeAnchor(S.text, seg.start),
    voice: settings.voice, steps: settings.steps, speed: settings.speed,
  });
  // 뷰어의 읽기 진행도도 같이 올린다 (목록 진행 막대·완독·최근 읽은 도서)
  const progress = listenProgress(book.format, {
    // 끝까지 들었으면 본문 끝 기준 — 마지막 조각은 마지막 페이지 앞에서 시작할 수 있어 완독 처리가 안 됐다
    chapter: book.chapter, chapterCount: book.chapters.length, offset: atEnd ? S.text.length : seg.start,
    txtChunkStarts: book.format === 'epub' ? [] : txtChunkStarts(),
  });
  // 떠날 때(beacon)는 서버 버퍼를 거치지 않고 바로 저장 — BookOasis 창이 곧바로 다시 읽어 간다
  const progressBody = progress && JSON.stringify({ db_type: dbType, book_id: Number(bookId), ...progress, ...(useBeacon ? { flush_immediately: true } : {}) });
  try {
    if (useBeacon && navigator.sendBeacon) {
      navigator.sendBeacon('/api/media/tts/position', new Blob([body], { type: 'application/json' }));
      if (progressBody) { navigator.sendBeacon('/api/media/progress', new Blob([progressBody], { type: 'application/json' })); notifyProgress(); }
      return;
    }
    fetch('/api/media/tts/position', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body, keepalive: true }).catch(() => {});
    if (progressBody) fetch('/api/media/progress', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: progressBody, keepalive: true }).then(notifyProgress, () => {});
  } catch (e) { /* 동기화 실패는 재생에 영향 없음 */ }
}

// 읽기 진행도를 저장했다고 BookOasis 창에 알린다 → 목록/상세/홈이 새로고침 없이 갱신된다 (static/js/tts_progress_listener.js)
const progressChannel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('bookoasis-tts-progress') : null;
function notifyProgress() {
  try { progressChannel?.postMessage({ db_type: dbType, book_id: Number(bookId) }); } catch (e) { /* 무시 */ }
}

// TXT 뷰어의 4000자 페이지 시작 위치 (본문이 바뀔 때만 다시 계산)
let txtStartsCache = { text: null, starts: [] };
function txtChunkStarts() {
  if (txtStartsCache.text !== S.text) txtStartsCache = { text: S.text, starts: chunkStarts(chunkText(S.text, 4000)) };
  return txtStartsCache.starts;
}

// ---- 모델 ----
async function modelCached() {
  if (!('caches' in self)) return false;
  if (isPhonon()) {
    // phonon-tts가 절대 URL을 키로 Cache API에 둔다 (가중치만 보면 충분하다 — 나머지는 작다)
    try {
      const cache = await caches.open(PHONON_CACHE_NAME);
      return !!(await cache.match(new URL(phononModelUrl('model.q8.gguf'), location.href).href));
    } catch (e) {
      return false;
    }
  }
  try {
    const cache = await caches.open(CACHE_NAME);
    const hits = await Promise.all(ONNX_MODELS.map((m) => cache.match(modelUrl(`onnx/${m}.onnx`))));
    return hits.every(Boolean);
  } catch (e) {
    return false;
  }
}

// 한자→한국식 음 변환표 (약 100KB, /static/lib는 오래 캐시된다). 못 받으면 한자를 그대로 넘긴다.
let hanjaReadings = null;
let hanjaPromise = null;
// 한 번만 받고, 쓰는 쪽은 끝날 때까지 기다린다 — 조각 키(서버 미리 만들기)에 변환 결과가 들어가므로
// 받기 전후로 같은 조각의 텍스트가 달라지면 안 된다. 표는 도서 메뉴와 같은 로더(tts_pregen_client.js)로 받는다.
function loadHanjaReadings() {
  if (!hanjaPromise) {
    hanjaPromise = loadSharedHanja().then((readings) => {
      hanjaReadings = readings;
      if (!readings) log('Hanja reading table not loaded — Hanja is read as is');
    });
  }
  return hanjaPromise;
}

async function loadModel(hasWebGpu, cached) {
  loadHanjaReadings();
  if (S.loading || S.tts) return;
  if (isPhonon()) { await loadPhonon(cached); return; }
  S.loading = true;
  $('modelCard').hidden = false;
  $('loadBtn').hidden = true;
  $('mcTitle').textContent = t(cached ? 'model_opening' : 'model_downloading');
  $('mcSub').textContent = t(cached ? 'model_opening_sub' : 'model_downloading_sub');
  renderStatus();
  let cache = null;
  if ('caches' in self) { try { cache = await caches.open(CACHE_NAME); } catch (e) { cache = null; } }
  const received = new Map();
  let fromCacheAll = true;
  const td = performance.now();
  try {
    const bufs = [];
    for (const m of ONNX_MODELS) {
      log(`Downloading ${m}.onnx`);
      const { buffer, fromCache, attempts, fromFallback } = await resumableFetch(modelUrl(`onnx/${m}.onnx`), {
        cache,
        fallbackUrl: `${MODEL_FALLBACK_BASE}/onnx/${m}.onnx`,
        onProgress: ({ received: got }) => {
          received.set(m, got);
          const sum = [...received.values()].reduce((a, b) => a + b, 0);
          const ratio = Math.min(1, sum / TOTAL_MODEL_BYTES);
          $('dlBar').style.transform = `scaleX(${ratio})`;
          if (!cached) $('mcSub').textContent = t('model_progress', { got: Math.round(sum / 1e6), total: Math.round(TOTAL_MODEL_BYTES / 1e6) });
        },
      });
      fromCacheAll = fromCacheAll && fromCache;
      if (attempts > 1) log(`${m}.onnx: resumed ${attempts - 1} time(s) after interruptions`);
      if (fromFallback) log(`${m}.onnx: direct HF download blocked, fetched via server`);
      bufs.push(buffer);
    }
    const dlSec = (performance.now() - td) / 1000;
    $('mcSub').textContent = t('model_preparing');
    const want = $('backend').value;
    const eps = want === 'auto' ? (hasWebGpu && !IS_IOS ? ['webgpu', 'wasm'] : ['wasm']) : [want];
    // WASM 추론은 메인 스레드를 붙잡아 생성하는 동안 화면이 굳는다(iPad에서 "탭해서 듣기"가 안 눌림) →
    // ORT 프록시 워커로 돌린다. 프록시는 WebGPU와 같이 못 쓰고 첫 세션 전에 정해야 해서 WASM만 쓸 때만 켠다.
    if (eps[0] === 'wasm') ort.env.wasm.proxy = true;
    let sessions = null, used = null;
    const ts = performance.now();
    for (const ep of eps) {
      try {
        sessions = [];
        for (let i = 0; i < ONNX_MODELS.length; i++) {
          sessions.push(await ort.InferenceSession.create(new Uint8Array(bufs[i]), { executionProviders: [ep], graphOptimizationLevel: 'all' }));
        }
        used = ep; break;
      } catch (e) { log(`${ep} session failed: ${e.message}`); }
    }
    if (!used) throw new Error('Session creation failed on every backend');
    const onnxDir = `${MODEL_BASE}/onnx`;
    if (ort.env.wasm.proxy) sessions = sessions.map(copyingInputs);
    S.tts = new TextToSpeech(await loadCfgs(onnxDir), await loadTextProcessor(onnxDir), ...sessions);
    kv($('loadInfo'), {
      'Backend': used.toUpperCase(),
      'Download': fromCacheAll ? `${dlSec.toFixed(1)}s from browser cache` : `${dlSec.toFixed(1)}s`,
      'Session ready': `${((performance.now() - ts) / 1000).toFixed(1)}s`,
    });
    log(`Model ready (${used})`);
    // WASM은 음질 8이면 실시간보다 느리다(iPad 0.9배 → 조각마다 끊김, 4면 1.6배 — 2026-09-27 실측).
    // 다른 기기(WebGPU)에서 이어받은 8도 여기서 4로 내린다. 이 기기에서 직접 8을 고르는 건 막지 않는다.
    if (used === 'wasm' && settings.steps > WASM_MAX_STEPS) {
      settings.steps = WASM_MAX_STEPS;
      log(`WASM: quality capped at ${WASM_MAX_STEPS}`);
    }
    $('modelCard').hidden = true;
    updateControls();
    if (autoplayWanted) setTimeout(startAutoplay, 0);
    if (S.genNeedsModel && S.active) { S.genNeedsModel = false; generatorLoop(S.token); }
  } catch (e) {
    log('Model load failed: ' + e.message);
    $('mcTitle').textContent = t('model_failed');
    $('mcSub').textContent = e.message;
    $('loadBtn').textContent = t('model_retry');
    $('loadBtn').hidden = false;
  } finally {
    S.loading = false;
    renderStatus();
    renderPlayBtn();
  }
}

// ---- Phonon ----
let phononLib = null; // 동적 import한 phonon-tts 모듈 (encodeWav)
async function loadPhonon(cached) {
  S.loading = true;
  $('modelCard').hidden = false;
  $('loadBtn').hidden = true;
  $('mcTitle').textContent = t(cached ? 'model_opening' : 'model_downloading');
  $('mcSub').textContent = t(cached ? 'model_opening_sub' : 'phonon_downloading_sub');
  renderStatus();
  const received = new Map();
  const tl = performance.now();
  let failed = null;
  try {
    phononLib = await import(PHONON_LIB_URL);
    // CPU(WASM 워커)로만 생성한다. WebGPU는 훨씬 빠르지만 기기·드라이버에 따라 장애가 많았다(3.2.9 사용자 보고, 3.3.0에서 뺌).
    const tts = await phononLib.PhononTTS.load({
      lang: 'ko', model: phononModelSpec(), device: 'cpu', voices: [settings.voice],
      onProgress: ({ file, loaded }) => {
        received.set(file, loaded);
        const sum = [...received.values()].reduce((a, b) => a + b, 0);
        $('dlBar').style.transform = `scaleX(${Math.min(1, sum / PHONON_TOTAL_BYTES)})`;
        if (!cached) $('mcSub').textContent = t('model_progress', { got: Math.round(sum / 1e6), total: Math.round(PHONON_TOTAL_BYTES / 1e6) });
      },
    });
    S.tts = tts;
    kv($('loadInfo'), {
      'Engine': 'Phonon 40M (ko)',
      'Backend': `${String(tts.device).toUpperCase()}${tts.deviceReason ? ` — ${tts.deviceReason}` : ''}`,
      'Threads': `${tts.threads}${tts.threadsReason ? ` — ${tts.threadsReason}` : ''}`,
      'Load': `${((performance.now() - tl) / 1000).toFixed(1)}s`,
    });
    log(`Phonon ready (${tts.device}, ${tts.threads} threads)`);
    $('modelCard').hidden = true;
    updateControls();
    if (autoplayWanted) setTimeout(startAutoplay, 0);
    if (S.genNeedsModel && S.active) { S.genNeedsModel = false; generatorLoop(S.token); }
  } catch (e) {
    failed = e;
  } finally {
    S.loading = false;
    renderStatus();
    renderPlayBtn();
  }
  if (!failed) return;
  // 서버가 모델을 못 받았거나(외부 접속 차단 등, 서버 502), 브라우저가 wasm SIMD를 못 쓰는 경우
  log(`Phonon load failed: ${failed.message} — falling back to Supertonic`);
  toast(t('phonon_fallback'));
  switchToSupertonic();
  if (await modelCached()) {
    await loadModel(env.hasWebGpu, true);
  } else {
    $('mcTitle').textContent = t('model_needed');
    $('mcSub').textContent = t('model_needed_sub');
    $('loadBtn').textContent = t('model_download');
    $('loadBtn').hidden = false;
    $('modelCard').hidden = false;
  }
}

function switchToSupertonic() {
  engine = 'supertonic';
  env.hasWebGpu = false; // 넘어온 Supertonic도 자동이면 CPU로 연다 — Phonon이 실패한 기기에서 GPU까지 겹쳐 막히지 않게
  if (!VOICES.includes(settings.voice)) settings.voice = 'F1';
  applyRate();
  applyEngineUi();
  renderSettings();
  refreshServerAudio();
}

// Phonon은 속도 조건을 모델을 불러올 때만 받는다 → 속도는 <audio> 재생 속도로 맞춘다(음 높이 유지).
// 그래서 Phonon은 속도를 바꿔도 다시 만들지 않는다. Supertonic은 합성할 때 속도를 넣으므로 1배로 튼다.
function applyRate() {
  const rate = isPhonon() ? settings.speed : 1;
  player.preservesPitch = true;
  player.defaultPlaybackRate = rate;
  player.playbackRate = rate;
}

function applyEngineUi() {
  $('stepsGroup').closest('.field').hidden = isPhonon();
  $('voiceGroup').style.gridTemplateColumns = isPhonon() ? 'repeat(3, 1fr)' : '';
  $('engineNote').hidden = !isPhonon();
  $('backendRow').hidden = isPhonon(); // Phonon은 CPU 고정
  if (!S.tts && !S.loading) $('mcSub').textContent = t(isPhonon() ? 'phonon_needed_sub' : 'model_needed_sub');
}

// ORT 프록시는 입력 텐서의 버퍼를 워커로 옮겨(transfer) 원본을 비운다. st_helper는 음성 스타일·문장
// 텐서를 여러 번 넘기므로 두 번째부터 "The object can not be cloned"로 실패한다(iPad 실측) → 넘길 때마다 복사본을 준다.
function copyingInputs(session) {
  return {
    run: (feeds, ...rest) => session.run(Object.fromEntries(Object.entries(feeds).map(
      ([k, v]) => [k, new ort.Tensor(v.type, v.data.slice(), v.dims)])), ...rest),
  };
}

// ---- 서버 미리 만들기 (services/tts_pregen_service.py) ----
// 조각 키는 합성 입력 전체의 해시라 서버와 같은 텍스트·같은 설정일 때만 맞는다. 안 맞으면 기기에서 만든다.
let serverToken = 0;
let serverKeys = [];   // 현재 챕터·설정의 조각 키 (인덱스 = 조각 번호)
let serverWaitGaveUp = false; // 서버 조각을 한 번 기다리다 포기했으면 이번 재생에서는 더 기다리지 않는다
const LOOKUP_BATCH = 2000; // 서버 한 번 조회 한도(5000)보다 작게 나눠 묻는다 — 큰 TXT는 한 챕터에 1만 조각이 넘는다

async function lookupKeys(indices, token) {
  const found = new Map();
  for (let at = 0; at < indices.length; at += LOOKUP_BATCH) {
    const chunk = indices.slice(at, at + LOOKUP_BATCH);
    const res = await fetch('/api/media/tts/audio/lookup', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ db_type: dbType, keys: chunk.map((i) => serverKeys[i]) }),
    });
    const data = res.ok ? await res.json() : null;
    if (token !== serverToken || !data?.success) return null;
    for (const i of chunk) {
      const k = serverKeys[i];
      const sec = data.audio[k];
      if (sec) found.set(i, { url: `/api/media/tts/audio/${encodeURIComponent(dbType)}/${k}.m4a`, sec });
    }
  }
  return found;
}

function refreshServerAudio() {
  const token = ++serverToken;
  S.server = new Map();
  serverKeys = [];
  serverWaitGaveUp = false;
  // Phonon 음성은 서버에 미리 만들지 않는다(서버 엔진은 Supertonic) — 조각 키가 맞을 일이 없으니 묻지 않는다
  if (isPhonon() || !self.crypto?.subtle || !S.pieces.length) { S.serverReady = Promise.resolve(); return S.serverReady; }
  const pieces = S.pieces;
  const conf = { voice: settings.voice, steps: settings.steps, speed: settings.speed };
  S.serverReady = (async () => {
    try {
      await loadHanjaReadings();
      const keys = await Promise.all(pieces.map((p) => pieceKey(speakableText(p, hanjaReadings), conf)));
      if (token !== serverToken) return;
      serverKeys = keys;
      const found = await lookupKeys(keys.map((_, i) => i), token);
      if (!found) return;
      S.server = found;
      if (found.size) log(`Using server audio: ${found.size}/${pieces.length} pieces`);
      updateControls();
    } catch (e) {
      log(`Server audio lookup failed: ${e.message}`);
    }
  })();
  return S.serverReady;
}

// 서버가 이 책을 지금 설정으로 만드는 중인지 — 그렇다면 없는 조각은 곧 생기므로 잠깐 기다려 볼 만하다
function serverIsMaking() {
  const job = pregen.job;
  return !!job && PREGEN_ACTIVE.has(job.status) && job.voice === settings.voice
    && Number(job.steps) === Number(settings.steps) && Math.abs(job.speed - settings.speed) < 0.001;
}

// 만드는 중에는 앞으로 들을 구간에서 새로 생긴 조각을 주기적으로 찾아 넣는다 (전체를 다시 묻지 않는다)
async function refreshServerWindow(ahead = 200) {
  if (!serverKeys.length) return;
  const token = serverToken;
  const want = [];
  for (let i = S.cur; i < Math.min(serverKeys.length, S.cur + ahead); i++) if (!S.server.has(i)) want.push(i);
  if (!want.length) return;
  try {
    const found = await lookupKeys(want, token);
    if (!found || token !== serverToken) return;
    for (const [i, v] of found) S.server.set(i, v);
    if (found.size) { updateControls(); wakeGenerator(); }
  } catch (e) { /* 다음 확인 때 다시 */ }
}

// 서버가 곧 만들 조각이면 기기에서 만들기 전에 잠깐 기다린다. 한 번 기다려도 안 오면(서버가 다른 구간을
// 만드는 중) 이번 재생에서는 더 기다리지 않고 기기에서 만든다.
async function waitForServerPiece(i, token, maxSec = 40) {
  if (serverWaitGaveUp || !serverIsMaking() || !serverKeys[i]) return false;
  const until = performance.now() + maxSec * 1000;
  log(`Server is generating piece ${i + 1} — waiting`);
  while (performance.now() < until) {
    await new Promise((r) => setTimeout(r, 4000));
    if (token !== S.token) return false;
    const found = await lookupKeys([i], serverToken).catch(() => null);
    if (found?.has(i)) { S.server.set(i, found.get(i)); return true; }
    if (!serverIsMaking()) break;
  }
  serverWaitGaveUp = true;
  log('Gave up waiting for the server piece — generating on this device');
  return false;
}

// 서버에 없는 조각을 만나면 그때 모델을 불러온다. 저장된 모델이 없으면 받기 카드를 띄우고 멈춘다(받으면 이어서).
async function ensureModelForGeneration() {
  if (S.tts) return true;
  if (await modelCached()) {
    log('Piece not on server — loading the model');
    await loadModel(env.hasWebGpu, true);
  } else {
    log('Piece not on server — model download needed');
    $('modelCard').hidden = false;
  }
  return !!S.tts;
}

const pregen = { job: null, timer: null, busy: false, busyText: '' };
const PREGEN_ACTIVE = new Set(['queued', 'running']);

function qualityName(steps) {
  const q = STEPS.find(([v]) => v === Number(steps));
  return q ? t(q[1]) : String(steps);
}

function renderPregen() {
  if (!PREGEN_ENABLED) return;
  $('pregenField').hidden = false;
  const job = pregen.job;
  const conf = job ? `${job.voice} · ${qualityName(job.steps)} · ${job.speed}×` : '';
  let text = t('pregen_none');
  if (pregen.busy) text = pregen.busyText || t('pregen_preparing');
  else if (job && PREGEN_ACTIVE.has(job.status)) text = t('pregen_running', { pct: job.percent, conf });
  else if (job && job.status === 'done') {
    const same = job.voice === settings.voice && Number(job.steps) === Number(settings.steps) && Math.abs(job.speed - settings.speed) < 0.001;
    text = same ? t('pregen_done', { conf }) : t('pregen_done_other', { conf });
  } else if (job && job.status === 'failed') text = t('pregen_failed', { error: job.error || '' });
  else if (job && job.status === 'cancelled') text = t('pregen_cancelled');
  $('pregenStatus').textContent = text;
  const active = !!job && PREGEN_ACTIVE.has(job.status);
  $('pregenBtn').hidden = active;
  $('pregenBtn').disabled = pregen.busy || !S.pieces.length;
  $('pregenCancel').hidden = !active;
}

async function fetchPregenStatus() {
  if (!PREGEN_ENABLED || !bookId) return;
  try {
    const data = await getJson(`/api/media/tts/pregen/status?db_type=${encodeURIComponent(dbType)}&book_id=${encodeURIComponent(bookId)}&_ts=${Date.now()}`);
    const was = pregen.job;
    pregen.job = data.job;
    if (was && PREGEN_ACTIVE.has(was.status) && data.job?.status === 'done') {
      toast(t('pregen_ready_toast'));
      refreshServerAudio();
    } else if (data.job && PREGEN_ACTIVE.has(data.job.status)) {
      refreshServerWindow();
    }
  } catch (e) { /* 다음 확인 때 다시 */ }
  renderPregen();
  clearTimeout(pregen.timer);
  if (pregen.job && PREGEN_ACTIVE.has(pregen.job.status)) pregen.timer = setTimeout(fetchPregenStatus, 15000);
}

async function requestPregen() {
  if (pregen.busy || !PREGEN_ENABLED) return;
  if (!self.crypto?.subtle) { toast(t('pregen_https')); return; }
  pregen.busy = true;
  renderPregen();
  try {
    const data = await submitPregen({
      dbType, bookId, settings,
      format: book.format, chapterCount: book.format === 'epub' ? book.chapters.length : null,
      txtText: book.format === 'epub' ? null : S.text,
      startAt: { chapter: book.format === 'epub' ? book.chapter : 0, piece: S.cur },
      onProgress: (n, total) => { pregen.busyText = t('pregen_collecting', { n, total }); renderPregen(); },
    });
    pregen.job = data.job;
    serverWaitGaveUp = false;
    log(`Server pre-generation requested: ${data.pieceCount} pieces (${data.created ? 'new job' : 'job in progress'})`);
    toast(t('pregen_requested'));
  } catch (e) {
    log(`Server pre-generation request failed: ${e.message}`);
    toast(t('pregen_request_failed', { error: e.message }));
  } finally {
    pregen.busy = false;
    pregen.busyText = '';
    fetchPregenStatus();
  }
}

async function cancelPregen() {
  const job = pregen.job;
  if (!job) return;
  try {
    await fetch(`/api/media/tts/pregen/${job.id}?db_type=${encodeURIComponent(dbType)}`, { method: 'DELETE' });
  } catch (e) { /* 상태 확인으로 결과를 본다 */ }
  fetchPregenStatus();
}

async function ensureStyle() {
  const voice = settings.voice;
  if (S.styleVoice !== voice) {
    S.style = await loadVoiceStyle([modelUrl(`voice_styles/${voice}.json`)]);
    S.styleVoice = voice;
  }
  return S.style;
}

// ---- 생성 + 재생 ----
const player = $('player');

function releaseClip(i) {
  const clip = S.clips.get(i);
  if (clip) { if (!clip.server) URL.revokeObjectURL(clip.url); S.clips.delete(i); }
  planner.onPlayed(i);
}

function clearClips() {
  for (const i of [...S.clips.keys()]) releaseClip(i);
  planner.reset();
}

async function generatorLoop(token) {
  while (S.active && token === S.token) {
    if (S.genNext >= S.pieces.length) { if (atBookEnd()) prepareEndClip(); return; }
    if (!planner.shouldGenerate()) { await new Promise((r) => { wake = r; }); continue; }
    await S.serverReady;
    if (token !== S.token) return;
    const i = S.genNext;
    if (!S.server.has(i) && (await waitForServerPiece(i, token))) continue;
    if (token !== S.token) return;
    const srv = S.server.get(i);
    if (srv) {
      // 서버에 미리 만든 조각 — 추론 없이 받아서 튼다
      S.clips.set(i, { url: srv.url, audioSec: srv.sec, server: true });
      planner.onGenerated(i, srv.sec);
      S.genNext = i + 1;
      renderStats();
      if (S.waiting && S.cur === i) playCurrent();
      continue;
    }
    if (!S.tts) {
      // 서버에 없는 조각을 처음 만났다 — 이제야 모델이 필요하다
      if (!(await ensureModelForGeneration())) { S.genNeedsModel = true; return; }
      if (token !== S.token) return;
    }
    await loadHanjaReadings();
    if (isPhonon()) {
      if (!(await generatePhonon(i, token))) return;
      continue;
    }
    const style = await ensureStyle();
    const { steps, speed } = settings;
    const ts = performance.now();
    let result;
    try {
      const input = speakableText(S.pieces[i], hanjaReadings);
      result = await inferExclusive(() => S.tts._infer([input], ['ko'], style, steps, speed));
      // 엔진이 가끔 거의 무음을 낸다 — 초기 노이즈가 랜덤이라 다시 만들면 대부분 정상 (한 번만)
      if (token === S.token && isNearSilent(result.wav, S.tts.sampleRate, result.duration[0])) {
        log(`Piece ${i + 1} is nearly silent — regenerating`);
        result = await inferExclusive(() => S.tts._infer([input], ['ko'], style, steps, speed));
      }
    } catch (e) {
      log(`Piece ${i + 1} generation failed: ${e.message} — skipped`);
      S.genNext = i + 1; continue;
    }
    if (token !== S.token) return; // 그 사이 위치가 바뀌었으면 버린다
    const genSec = (performance.now() - ts) / 1000;
    const pad = new Array(Math.floor(0.25 * S.tts.sampleRate)).fill(0);
    const wav = result.wav.concat(pad);
    const audioSec = wav.length / S.tts.sampleRate;
    S.clips.set(i, { url: URL.createObjectURL(new Blob([writeWavFile(wav, S.tts.sampleRate)], { type: 'audio/wav' })), audioSec });
    planner.onGenerated(i, audioSec);
    S.genSec += genSec; S.audioSec += audioSec;
    S.genNext = i + 1;
    renderStats();
    if (document.hidden || i < 3) log(`Generated #${i + 1} ${genSec.toFixed(1)}s${document.hidden ? ' (screen off)' : ''}`);
    if (S.waiting && S.cur === i) playCurrent();
  }
}

// Phonon으로 조각 하나를 만들어 S.clips에 넣는다. 위치가 바뀌어 버려야 하면 false.
async function generatePhonon(i, token) {
  const ts = performance.now();
  const ac = new AbortController();
  S.genAbort = ac;
  let pcm;
  try {
    const input = phononText(speakableText(S.pieces[i], hanjaReadings));
    pcm = await S.tts.synth(input, { voice: settings.voice, signal: ac.signal });
  } catch (e) {
    if (token !== S.token) return false;
    log(`Piece ${i + 1} generation failed: ${e.message} — skipped`);
    S.genNext = i + 1;
    return true;
  } finally {
    if (S.genAbort === ac) S.genAbort = null;
  }
  if (token !== S.token) return false; // 그 사이 위치가 바뀌었으면 버린다
  const genSec = (performance.now() - ts) / 1000;
  const sr = S.tts.sampleRate;
  const wav = new Float32Array(pcm.length + Math.floor(0.25 * sr));
  wav.set(pcm);
  const audioSec = wav.length / sr;
  S.clips.set(i, { url: URL.createObjectURL(phononLib.encodeWav(wav, sr)), audioSec });
  planner.onGenerated(i, audioSec);
  S.genSec += genSec; S.audioSec += audioSec;
  S.genNext = i + 1;
  renderStats();
  if (document.hidden || i < 3) log(`Generated #${i + 1} ${genSec.toFixed(1)}s${document.hidden ? ' (screen off)' : ''}`);
  if (S.waiting && S.cur === i) playCurrent();
  return true;
}

function playCurrent() {
  const clip = S.clips.get(S.cur);
  renderNow();
  // 이어 듣기 위치를 아직 못 틀었으면 그 위치를 유지해 둔다 (대기 중 새로고침 대비)
  savePosition(storage, positionKey(dbType, bookId, book.chapter), S.cur,
    S.pendingOffset ? { total: S.pieces.length, offset: S.pendingOffset + 2.5 } : { total: S.pieces.length });
  if (!clip) {
    S.waiting = true;
    if (S.stallStart === null) S.stallStart = performance.now();
    renderStatus(); renderPlayBtn();
    return;
  }
  // 재생 시작/위치 이동 직후의 첫 대기는 끊김이 아니라 준비 시간이므로 세지 않는다
  if (S.waiting && S.stallStart !== null && S.playedInRun) {
    S.stalls++;
    log(`Resumed after a ${((performance.now() - S.stallStart) / 1000).toFixed(1)}s stall`);
  }
  S.waiting = false; S.stallStart = null; S.playedInRun = true; S.resumeTries = 0;
  S.listened = true;
  reportListen();
  player.dataset.prime = '0';
  player.src = clip.url;
  applyRate(); // src를 바꾸면 재생 속도가 defaultPlaybackRate로 돌아간다
  const offset = S.pendingOffset;
  S.pendingOffset = 0;
  if (offset > 0 && offset < clip.audioSec - 0.5) {
    player.addEventListener('loadedmetadata', () => { player.currentTime = offset; }, { once: true });
    log(`Playing piece ${S.cur + 1} from ${offset.toFixed(1)}s`);
  }
  player.play().catch((e) => log(`Playback failed #${S.cur + 1}: ${e.name} ${e.message}`));
  renderStatus(); renderPlayBtn();
}

// 위치 이동/설정 변경: 만들어 둔 오디오를 버리고 i번째부터 다시 생성한다
function restartAt(i, keepOffset = false) {
  if (!keepOffset) S.pendingOffset = 0; // 사용자가 위치/설정을 바꾸면 조각 처음부터
  S.token++;
  S.genAbort?.abort(); // Phonon은 요청을 차례로 처리하므로 버릴 조각을 끝까지 만들지 않게 멈춘다
  wakeGenerator();
  if (S.active && player.dataset.prime !== '1') player.pause();
  clearClips();
  S.cur = Math.max(0, Math.min(i, S.pieces.length - 1));
  S.genNext = S.cur;
  S.waiting = false; S.stallStart = null; S.playedInRun = false;
  if (!S.active) { renderNow(); return; }
  if (!S.pieces.length) { onFinished(); return; } // 표지뿐인 EPUB 항목 등
  generatorLoop(S.token);
  playCurrent();
}

function primeAudio() {
  // 첫 재생은 버튼 클릭(사용자 제스처) 안에서 열어 두어야 이후 자동 재생이 허용된다
  player.dataset.prime = '1';
  player.src = URL.createObjectURL(new Blob([writeWavFile(new Array(2400).fill(0), 24000)], { type: 'audio/wav' }));
  const p = player.play();
  p.catch(() => {});
  return p;
}

// 자동 시작: 브라우저 자동재생 정책상 이 페이지에서 사용자가 누른 적이 없으면 소리 재생이 막힌다
// (누른 곳은 원래 화면이라 새 페이지로 넘어오지 않는다). 막히면 되돌리고 화면 전체 "탭해서 듣기"를 띄운다.
// 홈 화면에 추가(PWA)했거나 미디어 재생 이력이 많으면 브라우저가 허용하기도 한다.
async function startAutoplay() {
  autoplayWanted = false;
  if (!canPlay() || S.active) return;
  togglePlay();
  try {
    await S.primePromise;
  } catch (e) {
    log(`Autoplay blocked (${e.name}) — showing tap to listen`);
    S.active = false; S.token++; wakeGenerator(); clearClips(); S.waiting = false;
    player.pause();
    renderPlayBtn(); renderStatus();
    $('tapStart').hidden = false;
  }
}
$('tapStart').onclick = () => {
  $('tapStart').hidden = true;
  if (!S.active) togglePlay();
};

function togglePlay() {
  if (!canPlay()) return;
  if (!S.active) {
    S.active = true;
    S.userPaused = false;
    S.primePromise = primeAudio();
    setMediaSession();
    follow(true, false);
    restartAt(S.cur, true);
  } else if (isPausedByUser() && !S.waiting) {
    S.userPaused = false;
    S.resumeTries = 0;
    player.play().catch((e) => log('Playback failed: ' + e.message));
  } else {
    // 생성 대기 중에 누르면 멈춘다 (다시 누르면 그 자리에서 이어서)
    S.userPaused = true;
    if (S.waiting) { S.active = false; S.token++; wakeGenerator(); clearClips(); S.waiting = false; }
    player.pause();
  }
  renderPlayBtn(); renderStatus();
}

player.addEventListener('ended', () => {
  if (player.dataset.prime === 'end') { player.dataset.prime = '0'; return; } // 책 끝 안내 음성
  if (player.dataset.prime === '1') { player.dataset.prime = '0'; if (!S.waiting) playCurrent(); return; }
  releaseClip(S.cur);
  wakeGenerator();
  if (S.cur + 1 < S.pieces.length) { S.cur++; playCurrent(); return; }
  onFinished();
});

function onFinished() {
  reportListen(true, false, true); // 끝까지 들은 위치를 바로 저장 → 진행도 100%, 완독
  savePosition(storage, positionKey(dbType, bookId, book.chapter), 0, { total: S.pieces.length, finished: true });
  if (book.format === 'epub' && $('autoNext').checked && book.chapter + 1 < book.chapters.length) {
    log('End of chapter — next chapter');
    changeChapter(book.chapter + 1, true);
  } else {
    // 책 끝: 뒤에 읽을 글자 없는 항목(판권·뒤표지)만 남아 마지막 챕터까지 못 가도 완독으로 기록한다
    const bookEnd = atBookEnd();
    if (S.listened && bookEnd) reportBookEnd();
    S.active = false; log('Reached the end'); toast(t('finished'));
    renderPlayBtn(); renderStatus();
    if (bookEnd) playEndClip();
  }
}

// ---- 책 끝 안내 음성 ----
// 화면이 꺼진 채 듣다가 책이 끝나면 토스트를 볼 수 없어 소리로 알린다.
// 엔진이 한국어 전용이라 화면 언어와 관계없이 한국어 문장이다.
const BOOK_END_TEXT = '책을 끝까지 읽었습니다.';
let endClip = null; // { key, promise → { url, audioSec } | null }

function atBookEnd() {
  return book.format !== 'epub' || book.chapter + 1 >= book.chapters.length;
}

function endClipKey() {
  // Phonon 속도는 재생 속도(applyRate)라 키에 넣지 않는다
  return isPhonon() ? `phonon|${settings.voice}` : `st|${settings.voice}|${settings.steps}|${settings.speed}`;
}

// 마지막 조각까지 만든 뒤(재생 중) 미리 만들어 두어, 책이 끝나면 바로 튼다.
// 모델이 없으면(서버에서 미리 만든 조각만 들은 경우) 안내 음성 때문에 모델을 받지는 않는다.
function prepareEndClip() {
  if (!S.tts) return null;
  const key = endClipKey();
  if (endClip?.key === key) return endClip.promise;
  if (endClip) endClip.promise.then((c) => { if (c) URL.revokeObjectURL(c.url); });
  const promise = synthEndClip().catch((e) => { log(`End-of-book voice failed: ${e.message}`); return null; });
  endClip = { key, promise };
  return promise;
}

async function synthEndClip() {
  if (isPhonon()) {
    const pcm = await S.tts.synth(phononText(BOOK_END_TEXT), { voice: settings.voice });
    const sr = S.tts.sampleRate;
    return { url: URL.createObjectURL(phononLib.encodeWav(pcm, sr)), audioSec: pcm.length / sr };
  }
  const style = await ensureStyle();
  const { steps, speed } = settings;
  const result = await inferExclusive(() => S.tts._infer([BOOK_END_TEXT], ['ko'], style, steps, speed));
  const sr = S.tts.sampleRate;
  return { url: URL.createObjectURL(new Blob([writeWavFile(result.wav, sr)], { type: 'audio/wav' })), audioSec: result.wav.length / sr };
}

async function playEndClip() {
  const token = S.token;
  const pending = prepareEndClip();
  if (!pending) return;
  const clip = await Promise.race([pending, new Promise((r) => { setTimeout(() => r(null), 15000); })]);
  // 기다리는 사이 사용자가 다시 재생했거나 위치를 옮겼으면 틀지 않는다
  if (!clip || token !== S.token || S.active) return;
  player.dataset.prime = 'end';
  player.src = clip.url;
  applyRate();
  player.play().catch((e) => { player.dataset.prime = '0'; log(`End-of-book voice playback failed: ${e.name} ${e.message}`); });
}

function reportBookEnd() {
  const progress = book.format === 'epub'
    ? listenProgress('epub', { chapter: book.chapters.length - 1, chapterCount: book.chapters.length })
    : listenProgress('txt', { offset: S.text.length, txtChunkStarts: txtChunkStarts() });
  if (!progress) return;
  fetch('/api/media/progress', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, keepalive: true,
    body: JSON.stringify({ db_type: dbType, book_id: Number(bookId), ...progress, flush_immediately: true }),
  }).then(notifyProgress, () => {});
}
for (const ev of ['play', 'pause', 'playing']) player.addEventListener(ev, () => { renderPlayBtn(); renderStatus(); });

// 화면이 꺼진 동안 조각을 갈아 끼운 직후 OS/브라우저가 재생을 멈추는 경우가 있다
// (삼성 인터넷, #17 재생 0.1초 뒤 pause — 2026-09-24 실측). 사용자가 멈춘 게 아니면 다시 튼다.
player.addEventListener('pause', () => {
  if (player.dataset.prime === '1' || player.ended || !S.active || S.userPaused || S.waiting) return;
  const clip = S.clips.get(S.cur);
  if (!clip || player.src !== clip.url) return; // 위치 이동 중
  if (S.resumeTries >= 3) { log(`Gave up auto-resume #${S.cur + 1}`); return; }
  S.resumeTries++;
  setTimeout(() => {
    if (!player.paused || S.userPaused || !S.active) return;
    log(`Unexpected pause → auto-resume attempt ${S.resumeTries} #${S.cur + 1}${document.hidden ? ' (screen off)' : ''}`);
    player.play().catch((e) => log(`Auto-resume failed: ${e.name} ${e.message}`));
  }, 300);
});
player.addEventListener('playing', () => { S.userPaused = false; });

// 조각 안 재생 위치까지 저장한다 — 일시정지 순간, 화면을 떠날 때, 재생 중 3초마다.
function saveOffset() {
  if (player.dataset.prime === '1' || player.ended || !S.pieces.length) return;
  const clip = S.clips.get(S.cur);
  if (!clip || player.src !== clip.url) return;
  savePosition(storage, positionKey(dbType, bookId, book.chapter), S.cur, { total: S.pieces.length, offset: player.currentTime });
}
let lastOffsetSave = 0;
player.addEventListener('pause', saveOffset);
player.addEventListener('timeupdate', () => {
  const now = performance.now();
  if (now - lastOffsetSave > 3000) { lastOffsetSave = now; saveOffset(); }
});
window.addEventListener('pagehide', () => { saveOffset(); reportListen(true, true); });
document.addEventListener('visibilitychange', () => {
  if (document.hidden) { saveOffset(); reportListen(true, true); log('Screen off / background'); return; }
  log('Screen visible again');
  renderNow({ instant: true }); // 꺼져 있는 동안은 강조/스크롤을 건너뛰었다
});
player.addEventListener('pause', () => { if (S.userPaused) reportListen(true); });

// ---- 진단 ----
for (const ev of ['ended', 'playing', 'pause', 'waiting', 'stalled', 'error']) {
  player.addEventListener(ev, () => {
    if (player.dataset.prime === '1') return;
    if (ev === 'playing' && !document.hidden) return;
    const err = ev === 'error' && player.error ? ` code=${player.error.code}` : '';
    log(`[audio] ${ev} #${S.cur + 1} @${player.currentTime.toFixed(1)}s${document.hidden ? ' (screen off)' : ''}${err}`);
  });
}
let beat = performance.now();
setInterval(() => {
  const now = performance.now();
  const lag = now - beat - 1000;
  if (lag > 1500) log(`Main thread lagged ${(lag / 1000).toFixed(1)}s${document.hidden ? ' (screen off)' : ''}`);
  beat = now;
}, 1000);

async function changeChapter(idx, keepPlaying) {
  book.chapter = idx;
  try { storage?.setItem(lastChapterKey(dbType, bookId), String(idx)); } catch (e) { /* 무시 */ }
  const wasActive = keepPlaying && S.active;
  S.token++; S.genAbort?.abort(); wakeGenerator(); clearClips(); S.active = false;
  follow(true, false);
  await loadText();
  if (wasActive) { S.active = true; setMediaSession(); restartAt(S.cur, true); }
  renderPlayBtn(); renderStatus();
}

function setMediaSession() {
  if (!('mediaSession' in navigator)) return;
  navigator.mediaSession.metadata = new MediaMetadata({
    title: book.title || 'BookOasis',
    artist: book.format === 'epub' ? book.chapters[book.chapter] || '' : '',
    album: t('media_album'),
  });
  const h = navigator.mediaSession.setActionHandler.bind(navigator.mediaSession);
  try {
    h('play', () => { log('[session] play requested'); S.userPaused = false; player.play(); });
    h('pause', () => { log('[session] pause requested'); S.userPaused = true; player.pause(); });
    h('previoustrack', () => { log('[session] previous requested'); restartAt(S.cur - 1); });
    h('nexttrack', () => { log('[session] next requested'); restartAt(S.cur + 1); });
  } catch (e) { /* 일부 브라우저는 핸들러 일부만 지원 */ }
}

// ---- 본문 렌더링 ----
// 조각마다 <span class="s" data-s=번호>. 문단은 PARAS_PER_BLOCK개씩 블록으로 묶어 둔다(나중에 창 방식 렌더링용).
// content-visibility:auto는 쓰지 않는다 — 건너뛴 블록의 높이가 추정치라 먼 위치로 점프하면 목표가
// 화면 밖으로 밀려났다(2026-09-26 실측). 대신 전체를 한 번 레이아웃한다: 1.3MB TXT 기준 데스크톱 약 0.5초.
const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' };
const esc = (s) => s.replace(/[&<>"]/g, (c) => ESC[c]);
let hlEls = [];

function renderText() {
  const tr = performance.now();
  const paras = paragraphRuns(S.text, S.segments);
  if (!paras.length) {
    placeholder(t('no_text'));
    hlEls = [];
    return;
  }
  const html = [];
  for (let b = 0; b < paras.length; b += PARAS_PER_BLOCK) {
    html.push('<div class="blk">');
    for (const runs of paras.slice(b, b + PARAS_PER_BLOCK)) {
      if (runs.length === 1 && runs[0].seg < 0) { html.push(`<p class="scene">${esc(S.text.slice(runs[0].from, runs[0].to))}</p>`); continue; }
      html.push('<p>');
      for (const r of runs) html.push(`<span class="s" data-s="${r.seg}">${esc(S.text.slice(r.from, r.to))}</span>`);
      html.push('</p>');
    }
    html.push('</div>');
  }
  $('text').innerHTML = html.join('');
  hlEls = [];
  void $('text').offsetHeight; // 레이아웃까지 포함해 잰다
  log(`Rendered text: ${paras.length.toLocaleString()} paragraphs, ${(performance.now() - tr).toFixed(0)}ms`);
}

// ---- 자동 스크롤 ----
// 사용자가 직접 스크롤(터치/휠/키)하면 따라가기를 멈추고 "읽는 곳으로" 버튼을 띄운다.
// 스크롤 이벤트 자체는 보지 않는다 — 우리가 부른 smooth 스크롤도 scroll 이벤트를 내기 때문.
let following = true;
// render=false: 곧이어 restartAt/loadText가 새 위치로 다시 그리므로 옛 위치로 한 번 더 스크롤하지 않는다
function follow(on, render = true) {
  following = on;
  $('toCurrent').hidden = on || !S.pieces.length || !ui.follow;
  if (on && render) renderNow({ instant: false });
}
function onUserScroll() {
  if (!following || !ui.follow) return;
  following = false;
  $('toCurrent').hidden = false;
}
window.addEventListener('wheel', onUserScroll, { passive: true });
window.addEventListener('touchmove', onUserScroll, { passive: true });
window.addEventListener('keydown', (e) => { if (['PageUp', 'PageDown', 'ArrowUp', 'ArrowDown', 'Home', 'End', ' '].includes(e.key) && e.target === document.body) onUserScroll(); });

function scrollToCurrent(instant) {
  const el = hlEls[0];
  if (!el) return;
  const topBar = document.querySelector('.top').getBoundingClientRect().bottom;
  const dockTop = $('dock').getBoundingClientRect().top;
  const rect = el.getBoundingClientRect();
  const band = dockTop - topBar;
  // 보이는 영역의 위쪽 15%~60% 안에 있으면 그대로 둔다 (문장마다 화면이 흔들리지 않게)
  if (!instant && rect.top >= topBar + band * 0.15 && rect.bottom <= topBar + band * 0.6) return;
  const target = window.scrollY + rect.top - topBar - band * 0.3;
  window.scrollTo({ top: Math.max(0, target), behavior: instant ? 'auto' : 'smooth' });
}

// ---- 화면 갱신 ----
function renderNow({ instant = false } = {}) {
  const n = S.pieces.length;
  $('seek').value = String(S.cur);
  $('seek').style.setProperty('--p', `${n > 1 ? (S.cur / (n - 1)) * 100 : 0}%`);
  $('pos').textContent = `${n ? (S.cur + 1).toLocaleString() : 0} / ${n.toLocaleString()}`;
  $('pct').textContent = `${n ? Math.floor((S.cur / n) * 100) : 0}%`;
  renderStats();
  if (document.hidden) return;
  for (const el of hlEls) el.classList.remove('cur');
  hlEls = [...$('text').querySelectorAll(`.s[data-s="${S.cur}"]`)];
  for (const el of hlEls) el.classList.add('cur');
  if (following && ui.follow) scrollToCurrent(instant);
}

function renderStats() {
  kv($('stats'), {
    'Position': `${S.pieces.length ? S.cur + 1 : 0} / ${S.pieces.length}`,
    'Buffer': `${Math.round(planner.bufferedSec)}s`,
    'Generation speed': S.genSec > 0 ? `${(S.audioSec / S.genSec).toFixed(1)}x` : '-',
    'Stalls': `${S.stalls}`,
    'Settings': isPhonon() ? `Phonon ${settings.voice} · ${settings.speed}×` : `${settings.voice} · quality ${settings.steps} · ${settings.speed}×`,
  });
}

// <audio>의 순간 상태가 아니라 의도로 그린다 — 조각을 갈아 끼울 때마다 pause 이벤트가 나서
// player.paused만 보면 문장 경계마다 ▶가 깜박인다. 자동 재개를 포기한 경우만 멈춘 것으로 본다.
function isPausedByUser() {
  return S.userPaused || (player.paused && S.resumeTries >= 3);
}

function renderPlayBtn() {
  const playing = S.active && !S.waiting && !isPausedByUser();
  const waiting = S.active && S.waiting;
  // 아이콘이 SVG라 .hidden 속성이 없다(HTMLElement 전용) — 속성을 직접 켜고 끈다
  $('icPlay').toggleAttribute('hidden', playing || waiting);
  $('icPause').toggleAttribute('hidden', !playing);
  $('icWait').toggleAttribute('hidden', !waiting);
  $('playBtn').setAttribute('aria-label', t(playing ? 'pause' : waiting ? 'waiting_stop' : 'play'));
}


function renderStatus() {
  let msg = '';
  if (S.loading) msg = t('status_model');
  else if (S.active && S.waiting) msg = t('status_generating');
  else if (S.active && isPausedByUser()) msg = t('status_paused');
  $('status').textContent = msg;
}

// ---- 문장 눌러서 이동 ----
let pickTimer = null;
let picked = null;
function clearPick() {
  for (const el of $('text').querySelectorAll('.s.pick')) el.classList.remove('pick');
  $('jumpChip').hidden = true;
  picked = null;
  clearTimeout(pickTimer);
}
$('text').addEventListener('click', (e) => {
  const span = e.target.closest('.s');
  if (!span) return;
  const i = Number(span.dataset.s);
  if (!(i >= 0) || getSelection().toString()) return;
  clearPick();
  if (i === S.cur) return;
  picked = i;
  for (const el of $('text').querySelectorAll(`.s[data-s="${i}"]`)) el.classList.add('pick');
  $('jumpText').textContent = S.pieces[i];
  $('jumpChip').hidden = false;
  $('toCurrent').hidden = true;
  pickTimer = setTimeout(() => { clearPick(); if (!following) $('toCurrent').hidden = false; }, 8000);
});
$('jumpGo').onclick = () => {
  const i = picked;
  clearPick();
  if (i === null) return;
  following = true;
  $('toCurrent').hidden = true;
  restartAt(i);
  if (!S.active) renderNow();
};
$('toCurrent').onclick = () => follow(true);

// ---- 시트 ----
function openSheet(id) {
  $('backdrop').hidden = false;
  $(id).hidden = false;
}
function closeSheets() {
  $('backdrop').hidden = true;
  $('settingsSheet').hidden = true;
  $('chapterSheet').hidden = true;
}
$('backdrop').onclick = closeSheets;
window.addEventListener('keydown', (e) => { if (e.key === 'Escape') { closeSheets(); $('devOverlay').hidden = true; } });

function segGroup(el, options, current, onPick) {
  el.replaceChildren(...options.map(([value, label]) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = label;
    b.setAttribute('aria-pressed', String(value === current));
    b.onclick = () => {
      for (const x of el.children) x.setAttribute('aria-pressed', 'false');
      b.setAttribute('aria-pressed', 'true');
      onPick(value);
    };
    return b;
  }));
}

// 음성/속도/음질이 바뀌면 만들어 둔 오디오를 버리고 지금 문장부터 다시 만든다
function changeVoice(patch) {
  Object.assign(settings, patch);
  $('speedBtn').textContent = `${settings.speed}×`;
  if (isPhonon() && Object.keys(patch).every((k) => k === 'speed')) {
    applyRate();
    renderStats();
    return;
  }
  S.genSec = 0; S.audioSec = 0;
  renderStats();
  refreshServerAudio();
  renderPregen();
  if (S.active) restartAt(S.cur);
}

function renderSettings() {
  const voices = isPhonon()
    ? PHONON_VOICES.map(([v, g]) => [v, t(g === 'F' ? 'voice_female_named' : 'voice_male_named', { name: v })])
    : VOICES.map((v) => [v, t(v.startsWith('F') ? 'voice_female' : 'voice_male', { n: v.slice(1) })]);
  segGroup($('voiceGroup'), voices, settings.voice, (v) => changeVoice({ voice: v }));
  segGroup($('speedGroup'), SPEEDS.map((v) => [v, `${v}×`]), settings.speed, (v) => changeVoice({ speed: v }));
  segGroup($('stepsGroup'), STEPS.map(([v, k]) => [v, t(k)]), settings.steps, (v) => changeVoice({ steps: v }));
  segGroup($('fontGroup'), FONT_SIZES.map((v) => [v, String(v)]), ui.fontSize, (v) => { ui.fontSize = v; saveUi(); applyUi(); renderNow({ instant: true }); });
  segGroup($('themeGroup'), THEMES.map(([v, k]) => [v, t(k)]), ui.theme, (v) => { ui.theme = v; saveUi(); applyUi(); });
  $('speedBtn').textContent = `${settings.speed}×`;
}
$('followToggle').onchange = () => { ui.follow = $('followToggle').checked; saveUi(); follow(ui.follow); };
$('settingsBtn').onclick = () => { renderSettings(); openSheet('settingsSheet'); };
$('speedBtn').onclick = () => {
  const next = SPEEDS[(SPEEDS.indexOf(settings.speed) + 1) % SPEEDS.length] ?? SPEEDS[1];
  changeVoice({ speed: next });
  toast(t('speed_toast', { speed: next }));
};

$('chapterBtn').onclick = () => {
  $('chapterList').replaceChildren(...book.chapters.map((t, i) => {
    const li = document.createElement('li');
    const b = document.createElement('button');
    b.type = 'button';
    if (i === book.chapter) b.setAttribute('aria-current', 'true');
    const n = document.createElement('span'); n.className = 'n'; n.textContent = String(i + 1);
    const name = document.createElement('span'); name.textContent = t;
    b.append(n, name);
    b.onclick = () => { closeSheets(); if (i !== book.chapter) changeChapter(i, true); };
    li.append(b);
    return li;
  }));
  openSheet('chapterSheet');
  $('chapterList').querySelector('[aria-current]')?.scrollIntoView({ block: 'center' });
};

// ---- 숨은 헌사 ----
// 듣기 엔진을 Phonon으로 바꾸게 된 계기. PC는 0을 다섯 번 연달아, 모바일은 설정 시트 제목("듣기 설정")을
// 다섯 번 연달아 누르면 나온다. 문구는 일부러 한국어 그대로 둔다(번역하지 않음). 누르면 닫힌다.
const DEDICATION = '(독립유공자의 후손이신) 조은정 여사님의 점자도서 제작에 조금이라도 도움이 되길 바랍니다.';
function fiveInARow(windowMs = 2000) {
  let times = [];
  return () => {
    const now = performance.now();
    times = times.filter((at) => now - at < windowMs);
    times.push(now);
    if (times.length < 5) return false;
    times = [];
    return true;
  };
}
const dedicationKey = fiveInARow();
const dedicationTap = fiveInARow();
let dedicationAudio = null;
function showDedication() {
  $('dedicationText').textContent = DEDICATION;
  $('dedication').hidden = false;
  speakDedication();
}
// 듣는 중이면 끊지 않는다. Phonon이 준비돼 있고 재생 중이 아닐 때만 읽어 준다.
async function speakDedication() {
  if (!isPhonon() || !S.tts || (S.active && !isPausedByUser())) return;
  try {
    const pcm = await S.tts.synth(phononText(DEDICATION), { voice: settings.voice });
    if ($('dedication').hidden) return;
    dedicationAudio = new Audio(URL.createObjectURL(phononLib.encodeWav(pcm, S.tts.sampleRate)));
    dedicationAudio.play().catch(() => {});
  } catch (e) { log(`Dedication speech failed: ${e.message}`); }
}
$('dedication').onclick = () => {
  $('dedication').hidden = true;
  dedicationAudio?.pause();
  dedicationAudio = null;
};
window.addEventListener('keydown', (e) => {
  if (e.key === '0' && !e.repeat && !/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) && dedicationKey()) showDedication();
});
$('settingsSheet').querySelector('h3').addEventListener('click', () => { if (dedicationTap()) showDedication(); });

// ---- 개발 로그 오버레이 ----
$('devBtn').onclick = () => { closeSheets(); renderStats(); $('devOverlay').hidden = false; $('log').scrollTop = 1e9; };
$('closeDev').onclick = () => { $('devOverlay').hidden = true; };
$('testLink').href = `/experimental/tts${location.search}`;
$('copyLog').onclick = async () => {
  const text = `${navigator.userAgent}\n${$('env').innerText}\n${$('loadInfo').innerText}\n${$('stats').innerText}\n---\n${$('log').textContent}`;
  try { await navigator.clipboard.writeText(text); $('copyLog').textContent = t('dev_copied'); setTimeout(() => { $('copyLog').textContent = t('dev_copy'); }, 1500); }
  catch (e) { const r = document.createRange(); r.selectNodeContents($('log')); getSelection().removeAllRanges(); getSelection().addRange(r); }
};

// ---- 조작 ----
// 닫기: 도서 메뉴/상세/뷰어는 새 탭으로 여니 그 탭을 닫아 원래 BookOasis 창으로 돌아간다.
// 스크립트가 연 탭이 아니면(주소를 직접 연 경우 등) 브라우저가 닫기를 막으므로, 같은 탭에서 첫 화면으로 간다
// (새 창을 띄우지 않는다 — 예전 ← 버튼은 BookOasis 창이 두 개가 되곤 했다).
$('closeBtn').onclick = () => {
  saveOffset();
  reportListen(true, true);
  window.close();
  setTimeout(() => { if (!window.closed) location.href = '/'; }, 150);
};
$('playBtn').onclick = togglePlay;
$('prevBtn').onclick = () => { follow(true, false); restartAt(S.cur - 1); };
$('nextBtn').onclick = () => { follow(true, false); restartAt(S.cur + 1); };
$('seek').oninput = () => {
  // 끄는 동안은 위치 표시만 바꾸고, 놓았을 때 이동한다
  const i = Number($('seek').value), n = S.pieces.length;
  $('seek').style.setProperty('--p', `${n > 1 ? (i / (n - 1)) * 100 : 0}%`);
  $('pos').textContent = `${(i + 1).toLocaleString()} / ${n.toLocaleString()}`;
  $('pct').textContent = `${n ? Math.floor((i / n) * 100) : 0}%`;
};
$('seek').onchange = () => {
  const i = Number($('seek').value);
  follow(true, false);
  restartAt(i);
  if (!S.active) renderNow({ instant: true }); // 먼 위치는 smooth 스크롤이 오래 걸린다
};
$('loadBtn').onclick = () => loadModel(env.hasWebGpu, false);

// 개발 편의: 스페이스 재생/정지, ←/→ 문장 이동 (입력창 밖에서만)
window.addEventListener('keydown', (e) => {
  if (e.target !== document.body || !S.tts) return;
  if (e.key === ' ') { e.preventDefault(); togglePlay(); }
  else if (e.key === 'ArrowLeft') restartAt(S.cur - 1);
  else if (e.key === 'ArrowRight') restartAt(S.cur + 1);
});

// ---- 시작 ----
const env = { hasWebGpu: false };
applyUi();
// 모델 카드가 뜨고 사라지며 하단 바 높이가 바뀐다 — 떠 있는 버튼 위치와 본문 아래 여백을 맞춘다
new ResizeObserver(() => {
  document.documentElement.style.setProperty('--dock-h', `${Math.ceil($('dock').getBoundingClientRect().height)}px`);
}).observe($('dock'));
function placeholder(msg) {
  const p = document.createElement('p'); p.className = 'placeholder'; p.textContent = msg;
  $('text').replaceChildren(p);
  hlEls = [];
}

// i18n.translateDOM은 aria-label을 다루지 않아 여기서 채운다
function translatePage() {
  window.i18n?.translateDOM();
  for (const el of document.querySelectorAll('[data-i18n-aria]')) el.setAttribute('aria-label', t(el.dataset.i18nAria.replace(/^tts\./, '')));
  document.documentElement.lang = window.i18n?.currentLang || 'ko';
  document.title = book.title ? `${t('page_title')} · ${book.title}` : t('page_title');
}

(async () => {
  try { await window.i18n?.init(); } catch (e) { /* 번역을 못 불러오면 템플릿의 한국어 그대로 */ }
  translatePage();
  applyEngineUi();
  env.hasWebGpu = await detectEnv();
  if (!bookId) {
    placeholder(t('no_book_id'));
    return;
  }
  try {
    await fetchSync();
    renderSettings();
    await loadBookInfo();
    await loadText();
  } catch (e) {
    log('Book load failed: ' + e.message);
    placeholder(e.message);
    return;
  }
  if (PREGEN_ENABLED) {
    $('pregenBtn').onclick = requestPregen;
    $('pregenCancel').onclick = cancelPregen;
    await fetchPregenStatus();
  }
  await S.serverReady;
  if (S.pieces.length && S.server.size === S.pieces.length) {
    // 이 챕터는 전부 서버에 있다 — 모델을 불러오지 않는다(배터리·메모리 절약, 느린 기기도 재생 가능)
    log('This chapter plays server pre-generated audio — model not loaded');
    updateControls(); renderStatus(); renderPlayBtn();
    if (autoplayWanted) setTimeout(startAutoplay, 0);
    return;
  }
  const cached = await modelCached();
  if (cached) {
    log('Model found in browser storage — loading it now');
    await loadModel(env.hasWebGpu, true);
  } else {
    $('modelCard').hidden = false;
  }
})();
