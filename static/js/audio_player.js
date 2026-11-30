// static/js/audio_player.js - 바닐라 JS 몰입형 오디오북 플레이어 코어 컨트롤러
import { createAudioProgressSync } from './audio_player_modules/progress_sync.js';
import { initAudioLifecycleAndShortcuts } from './audio_player_modules/lifecycle_shortcuts.js';
import { createMiniPlayerUiController } from './audio_player_modules/mini_player_ui.js';
import { createAudioPlaybackEngine } from './audio_player_modules/playback_engine.js';
import { registerAudioPlayerPublicApi } from './audio_player_modules/public_api.js';
import { createChapterDrawer } from './audio_player_modules/chapter_drawer.js';
import { getTrackCoverImage } from './audio_player_modules/track_cover.js';
import { createLyricsPanel } from './audio_player_modules/lyrics_panel.js';
import { remoteLog, refreshDiagState } from './remote_log.js';
import { formatClockDuration } from './utils/time.js';

let audioInstance = null;
let currentAudiobookData = null;
let currentTrackIndex = 0;

document.addEventListener('audiobook-track-completed', (event) => {
  const trackId = Number(event?.detail?.trackId || 0);
  if (!trackId) return;
  document.querySelectorAll(`[data-audiobook-track-completed="${trackId}"]`).forEach((dot) => {
    dot.classList.add('is-visible');
  });
});
let currentAudioPlayerViewMode = 'hidden'; // hidden | mini | full
let currentAudioSpeedIndex = 0;
let sleepTimerId = null;
let sleepMinutes = 0;
const audioSpeeds = [1.0, 1.25, 1.5, 1.75, 2.0, 0.75];
const sleepOptions = [0, 15, 30, 45, 60];
let currentSleepIndex = 0;
const playbackEngine = createAudioPlaybackEngine();

// ── 음악 모드 (오디오북 세션 '음악' 속성 카테고리: meta.is_music) ──────────────
// 진행 저장/이어듣기/배속/완료 배지 없이 곡 단위로 재생하고, 셔플·반복을 기기별로 기억한다.
const MUSIC_SHUFFLE_KEY = 'bookoasis.music.shuffle';
const MUSIC_REPEAT_KEY = 'bookoasis.music.repeat';
const MUSIC_REPEAT_MODES = ['off', 'all', 'one'];
const MUSIC_PREV_RESTART_SEC = 3;

function readMusicPref(key, fallback) {
  try {
    return window.localStorage.getItem(key) ?? fallback;
  } catch (e) {
    return fallback;
  }
}

function writeMusicPref(key, value) {
  try {
    window.localStorage.setItem(key, value);
  } catch (e) {}
}

let musicShuffle = readMusicPref(MUSIC_SHUFFLE_KEY, '0') === '1';
let musicRepeat = readMusicPref(MUSIC_REPEAT_KEY, 'off');
if (!MUSIC_REPEAT_MODES.includes(musicRepeat)) musicRepeat = 'off';
let musicPlayOrder = []; // 현재 앨범의 재생 순서(트랙 인덱스). 셔플이면 섞인 순서
let musicPlayOrderAlbumId = null;

function isMusicMode() {
  return !!(currentAudiobookData && currentAudiobookData.meta && currentAudiobookData.meta.is_music);
}

function buildMusicPlayOrder(startIndex) {
  const count = currentAudiobookData?.tracks?.length || 0;
  const order = Array.from({ length: count }, (_, i) => i);
  if (musicShuffle) {
    for (let i = order.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [order[i], order[j]] = [order[j], order[i]];
    }
    // 지금 곡을 맨 앞에 두어 셔플을 켜도 재생 중인 곡이 끊기지 않게 한다
    const pos = order.indexOf(startIndex);
    if (pos > 0) order.unshift(order.splice(pos, 1)[0]);
  }
  musicPlayOrder = order;
  musicPlayOrderAlbumId = currentAudiobookData?.meta?.id ?? null;
}

function ensureMusicPlayOrder() {
  const count = currentAudiobookData?.tracks?.length || 0;
  if (musicPlayOrderAlbumId !== (currentAudiobookData?.meta?.id ?? null) || musicPlayOrder.length !== count) {
    buildMusicPlayOrder(currentTrackIndex);
  }
}

// 재생 순서상 다음/이전 트랙 인덱스. 끝에 닿으면 반복 '전체'일 때만 처음으로 돌아가고, 아니면 -1
function getMusicNeighborIndex(step) {
  ensureMusicPlayOrder();
  const pos = musicPlayOrder.indexOf(currentTrackIndex);
  const nextPos = pos + step;
  if (nextPos >= 0 && nextPos < musicPlayOrder.length) return musicPlayOrder[nextPos];
  if (musicRepeat !== 'all' || musicPlayOrder.length === 0) return -1;
  if (step > 0 && musicShuffle) {
    buildMusicPlayOrder(-1);
    return musicPlayOrder[0];
  }
  return musicPlayOrder[step > 0 ? 0 : musicPlayOrder.length - 1];
}

function playMusicTrackAt(index) {
  const track = currentAudiobookData?.tracks?.[index];
  if (!track) return;
  currentTrackIndex = index;
  openAudioPlayerModal(currentAudiobookData, track.id, 0, { viewMode: currentAudioPlayerViewMode || 'mini' });
}

function updateMusicControls() {
  const shuffleBtn = document.getElementById('btn-audio-shuffle');
  if (shuffleBtn) shuffleBtn.setAttribute('aria-pressed', musicShuffle ? 'true' : 'false');
  const repeatBtn = document.getElementById('btn-audio-repeat');
  if (repeatBtn) repeatBtn.dataset.repeat = musicRepeat;
  const repeatLabel = document.getElementById('audio-player-repeat-label');
  if (repeatLabel) repeatLabel.textContent = musicRepeat === 'one' ? 'Repeat 1' : (musicRepeat === 'all' ? 'Repeat All' : 'Repeat');
}

export function toggleMusicShuffle() {
  musicShuffle = !musicShuffle;
  writeMusicPref(MUSIC_SHUFFLE_KEY, musicShuffle ? '1' : '0');
  buildMusicPlayOrder(currentTrackIndex);
  updateMusicControls();
}

export function openAudioPlayerShuffled(audiobookId) {
  musicShuffle = true;
  writeMusicPref(MUSIC_SHUFFLE_KEY, '1');
  musicPlayOrderAlbumId = null; // 새로 섞는다
  return openAudioPlayer(audiobookId);
}

export function cycleMusicRepeat() {
  musicRepeat = MUSIC_REPEAT_MODES[(MUSIC_REPEAT_MODES.indexOf(musicRepeat) + 1) % MUSIC_REPEAT_MODES.length];
  writeMusicPref(MUSIC_REPEAT_KEY, musicRepeat);
  updateMusicControls();
}

function handleMusicTrackEnded() {
  if (musicRepeat === 'one' && audioInstance) {
    audioInstance.currentTime = 0;
    toggleAudioPlay(true);
    return;
  }
  const nextIndex = getMusicNeighborIndex(1);
  if (nextIndex >= 0) {
    playMusicTrackAt(nextIndex);
  } else {
    updatePlaybackToggleButtons(false);
  }
}

const lyricsPanel = createLyricsPanel({
  onSeek: (time) => {
    if (!audioInstance || !Number.isFinite(time)) return;
    audioInstance.currentTime = time;
    if (audioInstance.paused) toggleAudioPlay(true);
  }
});

function cleanArtist(value) {
  const text = String(value || '').trim();
  return text && text !== '-' ? text : '';
}

const progressSync = createAudioProgressSync({
  getAudioInstance: () => audioInstance,
  getAudiobookData: () => currentAudiobookData,
  getCurrentTrackIndex: () => currentTrackIndex,
  getPlaybackRate: () => audioSpeeds[currentAudioSpeedIndex],
  onProgressSaved: (result) => {
    if (!currentAudiobookData || !Array.isArray(currentAudiobookData.tracks)) return;
    const savedTrackId = Number(result?.track_id || 0);
    if (!savedTrackId) return;

    const track = currentAudiobookData.tracks.find((row) => Number(row?.id || 0) === savedTrackId);
    if (!track) return;

    const nextPct = Number(result?.track_progress_pct || 0);
    if (Number.isFinite(nextPct)) {
      track.track_progress_pct = Math.max(0, Math.min(100, nextPct));
    }
    track.is_track_completed = Number(result?.track_is_completed) === 1 ? 1 : 0;

    const allTracksCompleted = currentAudiobookData.tracks.length > 0
      && currentAudiobookData.tracks.every((row) => Number(row?.is_track_completed) === 1);  // 완료 기준(%)은 서버가 사용자 설정으로 판정

    if (allTracksCompleted) {
      document.querySelectorAll(`[data-audiobook-completed="${currentAudiobookData.meta?.id || ''}"]`).forEach((badge) => {
        badge.classList.add('is-visible');
      });
      const cardCover = document.querySelector(`.book-card[data-book-id="${currentAudiobookData.meta?.id || ''}"] .book-card-cover`);
      if (cardCover && !cardCover.querySelector('.book-card-audiobook-completed')) {
        const completedDot = document.createElement('span');
        completedDot.className = 'book-card-audiobook-completed';
        completedDot.title = window.i18n?.t('detail.audiobook_completed') || '청취 완료';
        completedDot.setAttribute('aria-label', completedDot.title);
        cardCover.appendChild(completedDot);
      }
    }

    updateMiniPlayerUi();
  }
});

const miniPlayerUi = createMiniPlayerUiController({
  getCurrentViewMode: () => currentAudioPlayerViewMode,
  setCurrentViewMode: (mode) => {
    currentAudioPlayerViewMode = mode;
  },
  getAudiobookData: () => currentAudiobookData,
  getCurrentTrackIndex: () => currentTrackIndex,
  getAudioInstance: () => audioInstance,
  getEffectiveTrackDuration,
  updatePlaybackToggleButtons
});

const chapterDrawer = createChapterDrawer({
  getAudiobookData: () => currentAudiobookData,
  getCurrentTrackIndex: () => currentTrackIndex,
  getViewMode: () => currentAudioPlayerViewMode,
  openTrack: (trackId, startTime, options) => openAudioPlayerModal(currentAudiobookData, trackId, startTime, options)
});

function isMiniBarFeatureEnabled() {
  return miniPlayerUi.isMiniBarFeatureEnabled();
}

function getInitialAudioPlayerViewMode() {
  const configuredMode = (typeof window !== 'undefined' && window.__audioMiniPlayerMode)
    ? String(window.__audioMiniPlayerMode)
    : 'mini';

  // right_dock 설정에서는 재생 시작 시 전체 모달 대신 우측 패널로 진입한다.
  if (configuredMode === 'right_dock' && isMiniBarFeatureEnabled()) {
    return 'mini';
  }

  return 'full';
}

function initMiniBarDrag() {
  miniPlayerUi.init();
}

function setupWebAudioGainNode(audioEl) {
  playbackEngine.setupWebAudioGainNode(audioEl);
}


function initAudioPlayerDelegation() {
  if (window.__audioPlayerDelegationBound) return;

  document.addEventListener('click', (event) => {
    const target = event && event.target && typeof event.target.closest === 'function'
      ? event.target.closest('[data-role="audio-player-action"], [data-role="audio-chapter-track"]')
      : null;
    if (!target) return;

    event.preventDefault();

    if (target.getAttribute('data-role') === 'audio-chapter-track') {
      const trackId = Number.parseInt(target.getAttribute('data-track-id') || '', 10);
      if (Number.isFinite(trackId) && trackId > 0) {
        selectChapterTrack(trackId);
      }
      return;
    }

    const action = target.getAttribute('data-action');
    const rawValue = target.getAttribute('data-value');
    if (action === 'mini-drag-handle') return;
    if (action === 'toggle-mini-peek') {
      miniPlayerUi.toggleMiniPeek();
      return;
    }
    if (action === 'open-full' && miniPlayerUi.shouldSuppressOpenFull()) return;
    if (action === 'open-full' && miniPlayerUi.revealIfCollapsed()) return;
    if (action === 'close' && miniPlayerUi.shouldBlockClose()) return;
    if (action === 'close') return closeAudioPlayerModal();
    if (action === 'open-full') return expandAudioPlayerModal();
    if (action === 'dismiss-mini') return stopAndHideAudioPlayer();
    if (action === 'bookmark') return toggleAudioBookmark();
    if (action === 'fullscreen') return toggleAudioFullscreen();
    if (action === 'prev-track') return playPrevTrack();
    if (action === 'next-track') return playNextTrack();
    if (action === 'skip') return audioPlayerSkip(Number.parseFloat(rawValue || '0') || 0);
    if (action === 'toggle-play') return toggleAudioPlay();
    if (action === 'cycle-speed') return cycleAudioSpeed();
    if (action === 'toggle-chapters') return toggleAudioChapterDrawer();
    if (action === 'set-volume') return setAudioVolume(rawValue);
    if (action === 'cycle-sleep') return cycleSleepTimer();
    if (action === 'toggle-shuffle') return toggleMusicShuffle();
    if (action === 'cycle-repeat') return cycleMusicRepeat();
    if (action === 'toggle-lyrics') return lyricsPanel.toggle();
  }, true);

  document.addEventListener('input', (event) => {
    const target = event && event.target;
    if (!target || !(target.matches instanceof Function)) return;
    if (!target.matches('[data-role="audio-player-input"]')) return;

    const action = target.getAttribute('data-action');
    if (action === 'set-volume') {
      setAudioVolume(target.value);
    }
  }, true);

  window.__audioPlayerDelegationBound = true;
}

initAudioPlayerDelegation();
initMiniBarDrag();

export async function openAudioPlayer(audiobookId, trackIdOrTitle = null, startTime = 0) {
  try {
    const res = await fetch(`/api/media/detail?type=audiobook&representative_book_id=${audiobookId}`);
    if (!res.ok) throw new Error('Audiobook detail fetch failed');
    const data = await res.json();
    if (!data.success || !data.meta) throw new Error('Invalid audiobook data');

    currentAudiobookData = {
      meta: data.meta,
      tracks: data.books || []
    };

    // 음악: 곡을 고르지 않고 앨범을 열었는데 셔플이 켜져 있으면 무작위 곡부터
    if (isMusicMode() && !trackIdOrTitle && musicShuffle && currentAudiobookData.tracks.length > 0) {
      const randomIndex = Math.floor(Math.random() * currentAudiobookData.tracks.length);
      trackIdOrTitle = currentAudiobookData.tracks[randomIndex].id;
    }

    openAudioPlayerModal(currentAudiobookData, trackIdOrTitle, startTime, {
      viewMode: getInitialAudioPlayerViewMode()
    });
  } catch (err) {
    console.error('[AudioPlayer] Error opening audio player:', err);
    if (typeof window.showToast === 'function') {
      window.showToast(i18n.t('audio.load_failed'), 'error');
    } else {
      alert(i18n.t('audio.load_failed'));
    }
  }
}

function setAudioPlayerViewMode(mode, options = {}) {
  miniPlayerUi.setViewMode(mode, options);
}

export function applyAudioMiniPlayerMode(mode) {
  miniPlayerUi.applyAudioMiniPlayerMode(mode);
  if (currentAudioPlayerViewMode === 'mini') {
    updateMiniPlayerUi();
  }
}

function updatePlaybackToggleButtons(isPlaying) {
  const playHtml = '<i class="lc lc-play" style="margin-left: 4px;"></i>';
  const pauseHtml = '<i class="lc lc-pause"></i>';
  const html = isPlaying ? pauseHtml : playHtml;

  const fullBtn = document.getElementById('btn-audio-play-toggle');
  if (fullBtn) fullBtn.innerHTML = html;

  const miniBtn = document.getElementById('btn-audio-mini-play-toggle');
  if (miniBtn) miniBtn.innerHTML = html;
}

let transcodeWarningRequestToken = 0;

function updateTranscodeWarning(audiobookId, trackId) {
  // 트랙 전환마다 이전 요청 결과가 늦게 도착해 엉뚱한 트랙 기준으로 배너를 갱신하지
  // 않도록, 매 호출마다 토큰을 새로 발급해 최신 호출만 반영한다.
  const requestToken = ++transcodeWarningRequestToken;
  const warningEl = document.getElementById('audio-player-transcode-warning');
  if (warningEl) warningEl.style.display = 'none';

  fetch(`/api/media/audiobooks/${audiobookId}/tracks/${trackId}/transcode-status`)
    .then(res => res.json())
    .then(data => {
      if (requestToken !== transcodeWarningRequestToken) return;
      if (warningEl) warningEl.style.display = (data && data.success && data.needs_transcode) ? 'block' : 'none';
    })
    .catch(() => {});
}

function setPlayButtonLoading(isLoading) {
  // 트랜스코딩 재시작(시킹) 등으로 재생이 잠깐 멈추는 구간(waiting)에는 재생 버튼 자리에
  // 스피너를 대신 보여준다 — 사용자가 "멈춘 건지 로딩 중인지" 구분할 수 없는 문제 대응.
  const fullBtn = document.getElementById('btn-audio-play-toggle');
  const miniBtn = document.getElementById('btn-audio-mini-play-toggle');
  if (isLoading) {
    const spinnerHtml = '<i class="lc lc-loader lc-spin"></i>';
    if (fullBtn) fullBtn.innerHTML = spinnerHtml;
    if (miniBtn) miniBtn.innerHTML = spinnerHtml;
  } else if (audioInstance) {
    updatePlaybackToggleButtons(!audioInstance.paused);
  }
}

function updateMiniPlayerUi() {
  miniPlayerUi.updateMiniPlayerUi();
}

export function expandAudioPlayerModal() {
  if (!currentAudiobookData) return;
  miniPlayerUi.markExpandGuard();
  setAudioPlayerViewMode('full');
  updateMiniPlayerUi();
}

export function openAudioPlayerModal(audioData, targetTrackId = null, startTime = 0, options = {}) {
  const modal = document.getElementById('audio-player-modal');
  if (!modal) return;
  refreshDiagState(); // viewer diagnostic log switch (lines go out only while an admin has it on)

  const requestedViewMode = options.viewMode || currentAudioPlayerViewMode || 'full';
  const isMiniTrackSwitch = (currentAudioPlayerViewMode === 'mini' && requestedViewMode === 'mini');

  const meta = audioData.meta || {};
  const tracks = audioData.tracks || [];
  if (tracks.length === 0) return;
  const isMusic = !!meta.is_music;
  modal.dataset.playerMode = isMusic ? 'music' : 'audiobook';

  let selectedIdx = 0;
  if (targetTrackId) {
    const foundIdx = tracks.findIndex(t => String(t.id) === String(targetTrackId) || t.title === targetTrackId);
    if (foundIdx !== -1) selectedIdx = foundIdx;
  }
  currentTrackIndex = selectedIdx;

  const currentTrack = tracks[currentTrackIndex];

  // DOM 요소를 업데이트합니다
  const headerTitleEl = document.getElementById('audio-player-header-title');
  const headerAuthorEl = document.getElementById('audio-player-header-author');
  const titleEl = document.getElementById('audio-player-title');
  const authorEl = document.getElementById('audio-player-author');
  const chapterBadgeEl = document.getElementById('audio-player-chapter-badge');
  const coverImg = document.getElementById('audio-player-cover');
  const coverPlaceholder = document.getElementById('audio-player-cover-placeholder');
  const backdrop = document.getElementById('audio-player-backdrop');

  if (headerTitleEl) headerTitleEl.textContent = meta.series_name || i18n.t('audio.default_title');
  if (headerAuthorEl) headerAuthorEl.textContent = meta.author || 'BookOasis';
  if (titleEl) titleEl.textContent = meta.series_name || i18n.t('audio.default_title');
  if (authorEl) authorEl.textContent = `${meta.author || i18n.t('plugin_view.unknown_author')}${meta.publisher ? ' · ' + meta.publisher : ''}`;
  if (chapterBadgeEl) chapterBadgeEl.textContent = currentTrack ? (currentTrack.title || `CHAPTER ${currentTrack.track_number}`) : 'CHAPTER 1';
  if (isMusic) {
    // 음악: 크게 곡 제목, 아래에 아티스트 · 앨범, 배지는 곡 순번
    const artist = cleanArtist(currentTrack.artist) || cleanArtist(meta.author);
    const album = meta.series_name || '';
    if (headerAuthorEl) headerAuthorEl.textContent = cleanArtist(meta.author);
    if (titleEl) titleEl.textContent = currentTrack.title || album;
    if (authorEl) authorEl.textContent = [artist, album].filter(Boolean).join(' · ');
    if (chapterBadgeEl) chapterBadgeEl.textContent = `${currentTrackIndex + 1} / ${tracks.length}`;
    ensureMusicPlayOrder();
    updateMusicControls();
  }

  // 앰비언트 배경 및 커버 렌더링 (음악: 곡별 커버 - 차트 모음은 곡마다 원래 앨범 아트가 다르다)
  const coverImage = getTrackCoverImage(meta, currentTrack);
  if (coverImage) {
    if (backdrop) backdrop.style.backgroundImage = `url('${coverImage}')`;
    if (coverImg) {
      coverImg.src = coverImage;
      coverImg.style.display = 'block';
      if (coverPlaceholder) coverPlaceholder.style.display = 'none';
      coverImg.onerror = () => {
        coverImg.style.display = 'none';
        if (coverPlaceholder) coverPlaceholder.style.display = 'flex';
        if (backdrop) backdrop.style.backgroundImage = 'none';
      };
    }
  } else {
    if (backdrop) backdrop.style.backgroundImage = 'none';
    if (coverPlaceholder) coverPlaceholder.style.display = 'flex';
    if (coverImg) coverImg.style.display = 'none';
  }

  setAudioPlayerViewMode(requestedViewMode === 'hidden' ? 'mini' : requestedViewMode, {
    skipMiniReposition: isMiniTrackSwitch
  });
  progressSync.resetProgressTracking();

  if (!audioInstance) {
    audioInstance = new Audio();
    // 대부분의 모바일 브라우저(iOS Safari, Android Chrome 공통)는 DOM에 붙어있지 않은
    // <audio> 엘리먼트를 화면 잠금/백그라운드 재생 세션으로 인정하지 않아, 화면이 다시
    // 보일 때까지 재생을 끊어버린다. new Audio()로 만든 엘리먼트는 기본적으로 DOM 트리에
    // 붙지 않으므로, 화면에는 보이지 않되(visually hidden) 문서에는 실제로 존재하도록
    // body에 추가해야 한다.
    audioInstance.style.position = 'fixed';
    audioInstance.style.width = '0';
    audioInstance.style.height = '0';
    audioInstance.style.opacity = '0';
    audioInstance.style.pointerEvents = 'none';
    document.body.appendChild(audioInstance);
    initAudioEvents();
  }

  setAudioVolume(audioInstance.volume ?? 1);

  const streamUrl = `/api/media/audiobooks/${meta.id}/tracks/${currentTrack.id}/stream`;
  audioInstance.src = streamUrl;
  audioInstance.playbackRate = isMusic ? 1.0 : audioSpeeds[currentAudioSpeedIndex];
  updateTranscodeWarning(meta.id, currentTrack.id);

  if (startTime > 0) {
    audioInstance.currentTime = startTime;
  } else if (!isMusic && meta.current_track_id === currentTrack.id && meta.current_time > 0) {
    audioInstance.currentTime = meta.current_time;
  }

  toggleAudioPlay(true);
  lyricsPanel.onTrackChange(meta, currentTrack);
  // 음악: 잠금화면에 곡 아티스트를 보여준다(앨범 아티스트가 비어 있는 모음집 대비)
  initMediaSession(isMusic ? {
    ...meta,
    author: cleanArtist(currentTrack.artist) || cleanArtist(meta.author),
    cover_image: coverImage
  } : meta, currentTrack);
  renderChapterList();
  updateMiniPlayerUi();
}

function getEffectiveTrackDuration() {
  if (audioInstance && Number.isFinite(audioInstance.duration) && audioInstance.duration > 0 && audioInstance.duration !== Infinity) {
    return audioInstance.duration;
  }
  if (currentAudiobookData && currentAudiobookData.tracks && currentAudiobookData.tracks[currentTrackIndex]) {
    const track = currentAudiobookData.tracks[currentTrackIndex];
    if (Number.isFinite(Number(track.duration)) && Number(track.duration) > 0) {
      return Number(track.duration);
    }
    if (Number.isFinite(Number(track.total_duration)) && Number(track.total_duration) > 0) {
      return Number(track.total_duration);
    }
    if (track.time_str && typeof track.time_str === 'string') {
      const parts = track.time_str.split(':').map(p => parseInt(p, 10));
      if (parts.length === 2 && !isNaN(parts[0]) && !isNaN(parts[1])) {
        return parts[0] * 60 + parts[1];
      } else if (parts.length === 3 && !isNaN(parts[0]) && !isNaN(parts[1]) && !isNaN(parts[2])) {
        return parts[0] * 3600 + parts[1] * 60 + parts[2];
      }
    }
  }
  return 0;
}

function initAudioEvents() {
  if (!audioInstance) return;

  const btnPlay = document.getElementById('btn-audio-play-toggle');
  const seekbar = document.getElementById('audio-player-seekbar');
  const currentTimeEl = document.getElementById('audio-player-current-time');
  const durationEl = document.getElementById('audio-player-duration');

  // iOS 핵심: play/playing 이벤트 시점에 AudioContext를 resume함.
  // createMediaElementSource 연결 이후 AudioContext가 suspended이면 소리가 나지 않음.
  playbackEngine.bindResumeOnPlay(audioInstance);

  audioInstance.ontimeupdate = () => {
    if (!audioInstance) return;
    const cur = audioInstance.currentTime || 0;
    const effDur = getEffectiveTrackDuration();
    const remain = Math.max(0, effDur - cur);

    if (currentTimeEl) currentTimeEl.textContent = formatTime(cur);
    if (durationEl) durationEl.textContent = effDur > 0 ? `-${formatTime(remain)}` : '-0:00';

    if (seekbar && effDur > 0 && !seekbar.dataset.isDragging) {
      seekbar.value = Math.min(100, Math.max(0, (cur / effDur) * 100));
    }

    scheduleProgressSnapshot();
    maybeAutoSaveProgress();
    lyricsPanel.sync(cur);
    updateMiniPlayerUi();
  };

  audioInstance.onpause = () => {
    updatePlaybackToggleButtons(false);
    remoteLog('audio-pause', {
      hidden: document.visibilityState,
      currentTime: audioInstance.currentTime,
      ended: audioInstance.ended,
      readyState: audioInstance.readyState,
      networkState: audioInstance.networkState
    });
    if (!audioInstance || audioInstance.ended) return;
    // 일시정지는 페이지 이탈이 아니므로 fetch keepalive 기반 강제 저장을 우선한다.
    saveProgress(false, { useBeacon: false, force: true });
  };

  // 화면 잠금 시 재생이 끊기는 문제를 실기기에서 진단하기 위한 원격 로깅.
  // stalled/suspend/waiting은 각각 다른 원인을 가리킨다: stalled=네트워크에서 데이터를
  // 못 받아옴, suspend=브라우저가 자체적으로 더 이상 데이터를 받아오지 않기로 결정함
  // (백그라운드 스로틀링의 전형적 신호), waiting=디코딩된 데이터가 부족해 재생이 멈춤.
  audioInstance.onstalled = () => remoteLog('audio-stalled', { currentTime: audioInstance.currentTime, hidden: document.visibilityState });
  audioInstance.onsuspend = () => remoteLog('audio-suspend', { currentTime: audioInstance.currentTime, hidden: document.visibilityState });
  audioInstance.onwaiting = () => {
    setPlayButtonLoading(true);
    remoteLog('audio-waiting', { currentTime: audioInstance.currentTime, hidden: document.visibilityState });
  };
  audioInstance.onerror = () => {
    setPlayButtonLoading(false);
    remoteLog('audio-error', {
      code: audioInstance.error ? audioInstance.error.code : null,
      message: audioInstance.error && audioInstance.error.message ? String(audioInstance.error.message).slice(0, 200) : null,
      hidden: document.visibilityState
    });
  };
  audioInstance.onplaying = () => {
    setPlayButtonLoading(false);
    remoteLog('audio-playing', { currentTime: audioInstance.currentTime, hidden: document.visibilityState });
  };

  audioInstance.onended = () => {
    if (isMusicMode()) {
      handleMusicTrackEnded();
      updateMiniPlayerUi();
      return;
    }
    if (currentAudiobookData && currentAudiobookData.tracks && currentTrackIndex < currentAudiobookData.tracks.length - 1) {
      playNextTrack();
    } else {
      updatePlaybackToggleButtons(false);
      const completedAudiobookId = currentAudiobookData?.meta?.id;
      saveProgress(true).then((result) => {
        if (!completedAudiobookId || (result && result.ok === false)) return;
        document.querySelectorAll(`[data-audiobook-completed="${completedAudiobookId}"]`).forEach((badge) => {
          badge.classList.add('is-visible');
        });
        const cardCover = document.querySelector(`.book-card[data-book-id="${completedAudiobookId}"] .book-card-cover`);
        if (cardCover && !cardCover.querySelector('.book-card-audiobook-completed')) {
          const completedDot = document.createElement('span');
          completedDot.className = 'book-card-audiobook-completed';
          completedDot.title = window.i18n?.t('detail.audiobook_completed') || '청취 완료';
          completedDot.setAttribute('aria-label', completedDot.title);
          cardCover.appendChild(completedDot);
        }
      });
    }
    updateMiniPlayerUi();
  };

  if (seekbar) {
    seekbar.oninput = () => {
      seekbar.dataset.isDragging = 'true';
    };
    seekbar.onchange = () => {
      const effDur = getEffectiveTrackDuration();
      if (audioInstance && effDur > 0) {
        const pct = parseFloat(seekbar.value) / 100;
        audioInstance.currentTime = pct * effDur;
      }
      delete seekbar.dataset.isDragging;
    };
  }
}

export function closeAudioPlayerModal() {
  if (!isMiniBarFeatureEnabled()) {
    stopAndHideAudioPlayer();
    return;
  }

  // full 모달 닫기는 재생 유지 + 미니바 축소로 동작
  if (audioInstance) {
    saveProgress(false);
  }
  setAudioPlayerViewMode('mini');
  const drawer = document.getElementById('audio-chapter-drawer');
  if (drawer) drawer.style.transform = 'translateY(100%)';
  updateMiniPlayerUi();
}

export function stopAndHideAudioPlayer() {
  if (document.fullscreenElement) {
    document.exitFullscreen().catch(() => {});
  }
  const hadAudio = !!audioInstance;
  if (audioInstance) {
    audioInstance.pause();
    // 명시적 종료(X/중지)는 페이지 이탈 상황이 아니므로 beacon 대신 fetch 강제 저장을 우선 사용.
    saveProgressInternal(false, { useBeacon: false, force: true }).catch(() => {});
  }

  // 일부 브라우저에서 pause 직후 currentTime 반영 지연이 있어 짧은 지연 후 1회 보강 저장.
  if (hadAudio) {
    setTimeout(() => {
      saveProgressInternal(false, { useBeacon: false, force: true }).catch(() => {});
    }, 120);
  }

  const drawer = document.getElementById('audio-chapter-drawer');
  if (drawer) drawer.style.transform = 'translateY(100%)';
  setAudioPlayerViewMode('hidden');
}

export function toggleAudioBookmark() {
  const msg = i18n.t('audio.bookmark_soon');
  if (typeof window.showToast === 'function') {
    window.showToast(msg, 'info');
  } else {
    alert(msg);
  }
}

export async function toggleAudioFullscreen() {
  const modal = document.getElementById('audio-player-modal');
  if (!modal) return;

  try {
    if (document.fullscreenElement) {
      await document.exitFullscreen();
      return;
    }
    if (typeof modal.requestFullscreen === 'function') {
      await modal.requestFullscreen();
    }
  } catch (err) {
    console.warn('[AudioPlayer] Fullscreen toggle failed:', err);
  }
}

export function toggleAudioPlay(forcePlay = null) {
  if (!audioInstance) return;
  setupWebAudioGainNode(audioInstance);
  playbackEngine.ensureAudioContextResumed();
  const btn = document.getElementById('btn-audio-play-toggle');
  const shouldPlay = forcePlay !== null ? forcePlay : audioInstance.paused;

  if (shouldPlay) {
    audioInstance.play().then(() => {
      if (btn) btn.innerHTML = '<i class="lc lc-pause"></i>';
      updatePlaybackToggleButtons(true);
      updateMiniPlayerUi();
    }).catch(e => console.log('[AudioPlayer] Play blocked:', e));
  } else {
    audioInstance.pause();
    if (btn) btn.innerHTML = '<i class="lc lc-play" style="margin-left: 4px;"></i>';
    updatePlaybackToggleButtons(false);
    updateMiniPlayerUi();
    // 저장은 onpause 핸들러에서 단일 경로로 처리한다.
  }
}

export function playPrevTrack() {
  if (!currentAudiobookData || !currentAudiobookData.tracks) return;
  if (isMusicMode()) {
    // 곡 초반이 지났으면 지금 곡을 처음부터, 아니면 재생 순서상 이전 곡
    const prevIndex = audioInstance && audioInstance.currentTime > MUSIC_PREV_RESTART_SEC ? -1 : getMusicNeighborIndex(-1);
    if (prevIndex >= 0) {
      playMusicTrackAt(prevIndex);
    } else if (audioInstance) {
      audioInstance.currentTime = 0;
      updateMiniPlayerUi();
    }
    return;
  }
  if (currentTrackIndex > 0) {
    saveProgress(false, { useBeacon: false, force: true });
    currentTrackIndex--;
    openAudioPlayerModal(currentAudiobookData, currentAudiobookData.tracks[currentTrackIndex].id, 0, { viewMode: currentAudioPlayerViewMode || 'mini' });
  } else {
    audioInstance.currentTime = 0;
    updateMiniPlayerUi();
  }
}

export function playNextTrack() {
  if (!currentAudiobookData || !currentAudiobookData.tracks) return;
  if (isMusicMode()) {
    const nextIndex = getMusicNeighborIndex(1);
    if (nextIndex >= 0) playMusicTrackAt(nextIndex);
    return;
  }
  if (currentTrackIndex < currentAudiobookData.tracks.length - 1) {
    saveProgress(false, { useBeacon: false, force: true });
    currentTrackIndex++;
    openAudioPlayerModal(currentAudiobookData, currentAudiobookData.tracks[currentTrackIndex].id, 0, { viewMode: currentAudioPlayerViewMode || 'mini' });
  }
}

export function audioPlayerSkip(seconds = 15) {
  if (!audioInstance) return;
  const effDur = getEffectiveTrackDuration();
  const maxTime = effDur > 0 ? effDur : (Number.isFinite(audioInstance.duration) ? audioInstance.duration : 0);
  const targetTime = Math.max(0, audioInstance.currentTime + seconds);
  audioInstance.currentTime = maxTime > 0 ? Math.min(maxTime, targetTime) : targetTime;
  scheduleProgressSnapshot();
}

export function cycleAudioSpeed() {
  currentAudioSpeedIndex = (currentAudioSpeedIndex + 1) % audioSpeeds.length;
  const speed = audioSpeeds[currentAudioSpeedIndex];
  if (audioInstance) {
    audioInstance.playbackRate = speed;
  }
  const label = document.getElementById('audio-player-speed-label');
  if (label) label.textContent = `${speed}x`;
}

export function toggleAudioChapterDrawer() {
  chapterDrawer.toggleAudioChapterDrawer();
}

function renderChapterList() {
  chapterDrawer.renderChapterList();
}

export function selectChapterTrack(trackId) {
  chapterDrawer.selectChapterTrack(trackId);
}

export function setAudioVolume(val) {
  const volume = playbackEngine.setVolume(audioInstance, val);

  const slider = document.getElementById('audio-volume-slider');
  if (slider && String(slider.value) !== String(volume)) {
    slider.value = String(volume);
  }

  const valueLabel = document.getElementById('audio-volume-value');
  if (valueLabel) {
    valueLabel.textContent = `${Math.round(volume * 100)}%`;
  }

  const icon = document.getElementById('audio-player-vol-icon');
  if (icon) {
    if (volume === 0) icon.className = 'lc lc-volume-x';
    else if (volume < 0.5) icon.className = 'lc lc-volume-1';
    else icon.className = 'lc lc-volume-2';
  }
}

export function cycleSleepTimer() {
  currentSleepIndex = (currentSleepIndex + 1) % sleepOptions.length;
  sleepMinutes = sleepOptions[currentSleepIndex];

  if (sleepTimerId) {
    clearTimeout(sleepTimerId);
    sleepTimerId = null;
  }

  const label = document.getElementById('audio-sleep-label');
  if (sleepMinutes > 0) {
    if (label) label.textContent = `${sleepMinutes}m`;
    sleepTimerId = setTimeout(() => {
      toggleAudioPlay(false);
      if (typeof window.showToast === 'function') {
        window.showToast(i18n.t('audio.sleep_timer_stopped'), 'info');
      }
    }, sleepMinutes * 60 * 1000);
  } else {
    if (label) label.textContent = 'Sleep';
  }
}

// 음악 모드는 진행(이어듣기/완료)을 저장하지 않는다
function saveProgress(isCompleted = false, options = {}) {
  if (isMusicMode()) return Promise.resolve(null);
  return progressSync.saveProgress(isCompleted, options);
}

function scheduleProgressSnapshot() {
  if (isMusicMode()) return;
  progressSync.scheduleProgressSnapshot();
}

function maybeAutoSaveProgress() {
  if (isMusicMode()) return;
  progressSync.maybeAutoSaveProgress();
}

function saveProgressInternal(isCompleted = false, options = {}) {
  if (isMusicMode()) return Promise.resolve(null);
  return progressSync.saveProgressInternal(isCompleted, options);
}

function formatTime(sec) {
  return formatClockDuration(sec, { emptyLabel: '0:00' });
}

function initMediaSession(meta, track) {
  playbackEngine.initMediaSession(meta, track, {
    onPlay: () => toggleAudioPlay(true),
    onPause: () => toggleAudioPlay(false),
    onSeekBackward: (details) => audioPlayerSkip(-(details.seekOffset ?? 15)),
    onSeekForward: (details) => audioPlayerSkip(details.seekOffset ?? 15),
    onPrevTrack: () => playPrevTrack(),
    onNextTrack: () => playNextTrack(),
    onSeekTo: (details) => {
      if (audioInstance && details.seekTime != null) {
        audioInstance.currentTime = details.seekTime;
      }
    }
  });
}

registerAudioPlayerPublicApi({
  openAudioPlayer,
  openAudioPlayerModal,
  closeAudioPlayerModal,
  toggleAudioBookmark,
  toggleAudioFullscreen,
  expandAudioPlayerModal,
  stopAndHideAudioPlayer,
  applyAudioMiniPlayerMode,
  toggleAudioPlay,
  playPrevTrack,
  playNextTrack,
  audioPlayerSkip,
  cycleAudioSpeed,
  toggleAudioChapterDrawer,
  selectChapterTrack,
  setAudioVolume,
  cycleSleepTimer,
  toggleMusicShuffle,
  cycleMusicRepeat,
  openAudioPlayerShuffled
});

function flushAudioProgressForLifecycle(useBeacon = false) {
  if (isMusicMode()) return;
  progressSync.flushAudioProgressForLifecycle(useBeacon);
}

initAudioLifecycleAndShortcuts({
  isModalOpen: () => {
    const modal = document.getElementById('audio-player-modal');
    return !!(modal && modal.style.display === 'block');
  },
  isAudioActive: () => !!(audioInstance && !audioInstance.paused),
  onEscape: () => closeAudioPlayerModal(),
  onTogglePlay: () => toggleAudioPlay(),
  onSkipBackward: () => audioPlayerSkip(-15),
  onSkipForward: () => audioPlayerSkip(15),
  onPageHide: () => flushAudioProgressForLifecycle(true),
  onBeforeUnload: () => flushAudioProgressForLifecycle(true),
  onVisibilityHidden: () => {
    // 화면 잠금/탭 전환 시 진행도 즉시 저장
    flushAudioProgressForLifecycle(true);
    if (audioInstance) {
      remoteLog('visibility-hidden', {
        paused: audioInstance.paused,
        currentTime: audioInstance.currentTime,
        readyState: audioInstance.readyState,
        networkState: audioInstance.networkState
      });
    }
  },
  onVisibilityVisible: () => {
    // iOS Safari는 화면 잠금 시 AudioContext를 강제 suspend 처리함.
    // 화면 복귀 시 명시적으로 resume하지 않으면 소리가 끊긴 채 유지됨.
    playbackEngine.ensureAudioContextResumed();
    if (audioInstance) {
      remoteLog('visibility-visible', {
        paused: audioInstance.paused,
        currentTime: audioInstance.currentTime,
        readyState: audioInstance.readyState,
        networkState: audioInstance.networkState
      });
    }
  }
});

// 화면 잠금 중에는 콘솔을 볼 수 없으므로, 재생 중일 때 주기적으로 상태를 서버 진단 로그로
// 흘려보내 currentTime이 실제로 멈추는 시점/paused로 바뀌는 시점을 추적한다.
// 잠금 중이 아닐 때, 진단 로그가 꺼져 있을 때는 아무것도 보내지 않는다.
// 30 s: at 5 s a 7-day session would be ~18 MB, more than the 10 MB diag file.
setInterval(() => {
  if (document.visibilityState !== 'hidden') return;
  if (!audioInstance) return;
  remoteLog('lockscreen-heartbeat', {
    paused: audioInstance.paused,
    currentTime: audioInstance.currentTime,
    readyState: audioInstance.readyState,
    networkState: audioInstance.networkState
  });
}, 30000);
