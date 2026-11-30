// Viewer diagnostic log (3.2.3). Lines go to logs/client_diag.log on the server, but only while an
// admin has the switch on (Settings > General > viewer diagnostic log). Readers see nothing.
//
// - State: GET /api/client-log/state once per viewer/audio/video open (refreshDiagState). While the
//   state is unknown, up to 20 lines wait in a buffer; when it turns out off, they are discarded.
// - Throttle: a burst of up to 6 lines (open/render/settings/fonts arrive together), refilled at 2 lines/s
//   per tab, so 120/min on average (the dropped count rides on the next line). A line equal to the
//   previous one for the same tag is skipped when the caller asks for dedupe.
// - Sending: queued lines go out together at most once per 2 s (fetch). When the page is hidden or
//   closed, the queue goes out with sendBeacon.
// - No book text, titles, file paths or book ids in the data (callers' responsibility).

const STATE_URL = '/api/client-log/state';
const LOG_URL = '/api/client-log';
const START_BUFFER_MAX = 20;
const BATCH_MAX_LINES = 20;
const BATCH_MAX_BYTES = 32 * 1024;
const FLUSH_DELAY_MS = 2000;
const LINES_PER_SEC = 2;
const BURST_LINES = 6;
const STATE_TIMEOUT_MS = 5000;

let diagState = 'unknown'; // 'unknown' | 'on' | 'off'
let diagUntilMs = 0;
let statePromise = null;
let seq = 0;
let startBuffer = [];
let queue = [];
let flushTimer = null;
let rateTokens = BURST_LINES;
let rateRefillAt = 0;
let droppedCount = 0;
const lastByTag = new Map();
let lifecycleBound = false;

const nowMs = () => Date.now();
const perfNow = () => (typeof performance !== 'undefined' && performance.now ? Math.round(performance.now()) : 0);

export function isDiagOn() {
  return diagState === 'on' && nowMs() < diagUntilMs;
}

// Hooks skip their work only when the state is known to be off. "Unknown" still goes through
// remoteLog, which buffers, so the first snapshot after open is not lost.
export function isDiagKnownOff() {
  return diagState === 'off' || (diagState === 'on' && nowMs() >= diagUntilMs);
}

function setOff() {
  diagState = 'off';
  diagUntilMs = 0;
  startBuffer = [];
  queue = [];
  if (flushTimer) { clearTimeout(flushTimer); flushTimer = null; }
}

export function refreshDiagState() {
  if (statePromise) return statePromise;
  statePromise = (async () => {
    let timer = null;
    try {
      const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
      if (ctrl) timer = setTimeout(() => ctrl.abort(), STATE_TIMEOUT_MS);
      const res = await fetch(STATE_URL, { credentials: 'same-origin', cache: 'no-store', signal: ctrl ? ctrl.signal : undefined });
      if (!res.ok) throw new Error(`state ${res.status}`);
      const body = await res.json();
      const remaining = Number(body && body.remaining_sec) || 0;
      if (body && body.enabled && remaining > 0) {
        diagState = 'on';
        diagUntilMs = nowMs() + remaining * 1000;
        bindLifecycle();
        if (startBuffer.length) {
          queue.push(...startBuffer);
          startBuffer = [];
          scheduleFlush();
        }
      } else {
        setOff();
      }
    } catch (e) {
      setOff();
    } finally {
      if (timer) clearTimeout(timer);
      statePromise = null;
    }
    return isDiagOn();
  })();
  return statePromise;
}

function takeRate() {
  const now = nowMs();
  if (!rateRefillAt) rateRefillAt = now;
  rateTokens = Math.min(BURST_LINES, rateTokens + ((now - rateRefillAt) / 1000) * LINES_PER_SEC);
  rateRefillAt = now;
  if (rateTokens < 1) {
    droppedCount += 1;
    return false;
  }
  rateTokens -= 1;
  return true;
}

// remoteLog(tag, data, { dedupe: true, dedupeIgnore: ['ev'] })
export function remoteLog(tag, data, options = {}) {
  try {
    if (isDiagKnownOff()) return;
    const payload = (data && typeof data === 'object') ? data : { msg: String(data) };

    if (options.dedupe) {
      const ignore = options.dedupeIgnore || [];
      const comparable = {};
      for (const k of Object.keys(payload)) if (!ignore.includes(k)) comparable[k] = payload[k];
      const key = JSON.stringify(comparable);
      if (lastByTag.get(tag) === key) return;
      lastByTag.set(tag, key);
    }
    if (!takeRate()) return;

    seq += 1;
    const head = { seq, t: perfNow() };
    if (droppedCount) { head.dropped = droppedCount; droppedCount = 0; }
    const line = { tag: String(tag), message: JSON.stringify({ ...head, ...payload }) };

    if (diagState === 'unknown') {
      if (startBuffer.length < START_BUFFER_MAX) startBuffer.push(line);
      refreshDiagState();
      return;
    }
    queue.push(line);
    scheduleFlush();
  } catch (e) {
    // Logging must never affect the viewer.
  }
}

function scheduleFlush() {
  if (flushTimer || !queue.length) return;
  flushTimer = setTimeout(() => {
    flushTimer = null;
    flush(false);
  }, FLUSH_DELAY_MS);
}

function takeBatch() {
  const batch = [];
  let bytes = 2;
  while (queue.length && batch.length < BATCH_MAX_LINES) {
    const size = queue[0].tag.length + queue[0].message.length + 32;
    if (batch.length && bytes + size > BATCH_MAX_BYTES) break;
    batch.push(queue.shift());
    bytes += size;
  }
  return batch;
}

export function flush(useBeacon) {
  try {
    if (!isDiagOn()) { if (isDiagKnownOff()) setOff(); return; }
    do {
      const batch = takeBatch();
      if (!batch.length) break;
      const body = JSON.stringify({ lines: batch });
      if (useBeacon && typeof navigator !== 'undefined' && navigator.sendBeacon) {
        navigator.sendBeacon(LOG_URL, new Blob([body], { type: 'application/json' }));
      } else {
        fetch(LOG_URL, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body,
          credentials: 'same-origin',
          keepalive: true
        }).catch(() => {});
        break; // routine flush: one request, the rest goes next time
      }
    } while (queue.length);
    scheduleFlush();
  } catch (e) {
    // ignore
  }
}

function bindLifecycle() {
  if (lifecycleBound || typeof window === 'undefined' || typeof document === 'undefined') return;
  lifecycleBound = true;
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') flush(true);
  });
  window.addEventListener('pagehide', () => flush(true));
}

// Test helper.
export function _resetRemoteLogForTest() {
  diagState = 'unknown';
  diagUntilMs = 0;
  statePromise = null;
  seq = 0;
  startBuffer = [];
  queue = [];
  if (flushTimer) clearTimeout(flushTimer);
  flushTimer = null;
  rateTokens = BURST_LINES;
  rateRefillAt = 0;
  droppedCount = 0;
  lastByTag.clear();
}

export function _pendingForTest() {
  return queue.slice();
}
