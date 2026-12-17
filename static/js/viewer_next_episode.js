// viewer_next_episode.js – 다음 편 이어서 보기 제어 모듈
import { state } from './state.js';
import { closeMediaViewer } from './viewer.js';

let nextEpisodeBusy = false;
let nextEpisodeModalOpen = false;
let noNextEpisodeAlertTimer = null;
let lastHandledBookId = null;
let lastHandledAt = 0;
let userInteractionSerial = 0;
let interactionTrackerBound = false;
let nextEpisodeArmBookId = null;
let nextEpisodeArmInteractionSerial = -1;

let lastScrollDirection = 'none';

function bindUserInteractionTracker() {
  if (interactionTrackerBound || typeof document === 'undefined') return;
  interactionTrackerBound = true;

  const markInteraction = (event) => {
    if (event && event.isTrusted === false) return;
    
    if (event && event.type === 'wheel') {
      lastScrollDirection = event.deltaY > 0 ? 'down' : 'up';
      if (event.deltaY < 0) {
        clearNextEpisodeArm();
      }
    } else if (event && event.type === 'keydown') {
      const isComic = state.currentViewerFormat === 'zip' || state.currentViewerFormat === 'cbz';
      const isRtl = isComic && (localStorage.getItem('comic_reading_direction') === 'rtl');
      
      const key = event.key;
      const isNextKey = isRtl
        ? (key === 'ArrowLeft' || key === 'ArrowDown' || key === ' ' || key === 'PageDown')
        : (key === 'ArrowRight' || key === 'ArrowDown' || key === ' ' || key === 'PageDown');
        
      const isPrevKey = isRtl
        ? (key === 'ArrowRight' || key === 'ArrowUp' || key === 'PageUp')
        : (key === 'ArrowLeft' || key === 'ArrowUp' || key === 'PageUp');

      if (isNextKey) {
        lastScrollDirection = 'down';
      } else if (isPrevKey) {
        lastScrollDirection = 'up';
        clearNextEpisodeArm();
      }
    } else if (event && (event.type === 'touchstart' || event.type === 'pointerdown')) {
      // 터치/포인터 입력은 우선 기본방향 down으로 세팅하되 이전의 up 락을 초기화
      lastScrollDirection = 'down';
    }

    userInteractionSerial += 1;
  };

  document.addEventListener('pointerdown', markInteraction, { capture: true, passive: true });
  document.addEventListener('touchstart', markInteraction, { capture: true, passive: true });
  document.addEventListener('wheel', markInteraction, { capture: true, passive: true });
  document.addEventListener('keydown', markInteraction, { capture: true });
  document.addEventListener('click', markInteraction, { capture: true, passive: true });
}

let nextEpisodeArmTime = 0;

function armNextEpisode(bookId) {
  nextEpisodeArmBookId = String(bookId ?? '');
  nextEpisodeArmInteractionSerial = userInteractionSerial;
  nextEpisodeArmTime = Date.now();
  lastScrollDirection = 'none';
}

export function clearNextEpisodeArm() {
  nextEpisodeArmBookId = null;
  nextEpisodeArmInteractionSerial = -1;
  nextEpisodeArmTime = 0;
  lastScrollDirection = 'none';
}

export function handleNextEpisode(currentBookId) {
  bindUserInteractionTracker();

  if (nextEpisodeBusy || nextEpisodeModalOpen) {
    return;
  }

  const currentBookIdKey = String(currentBookId ?? '');
  const isComic = state.currentViewerFormat === 'zip' || state.currentViewerFormat === 'cbz';

  // A wheel roll at the last page opens the prompt right away (2 rolls: prompt, then
  // continue). The prompt itself is the confirmation step, so arming would only add a
  // silent third roll. The wheel handler already needs a deliberate roll at the edge.
  if (Date.now() - (state.lastWheelPageTurnAt || 0) < 1000) {
    state.lastWheelPageTurnAt = 0;
    clearNextEpisodeArm();
    executeNextEpisodeFetch(currentBookId);
    return;
  }

  // [수정] 만약 아예 다른 책이거나 arming 정보가 없는데 serial이 비정상적으로 같거나 큰 경우 방어
  if (nextEpisodeArmBookId !== currentBookIdKey) {
    console.log(`[Viewer-Next] Arming next episode for book: ${currentBookIdKey}. Resetting arm state. Current serial: ${userInteractionSerial}`);
    // 책이 달라진 시점이므로 Arming 데이터를 초기화하고 새로 지정
    armNextEpisode(currentBookIdKey);
    return;
  }

  if (isComic) {
    const elapsed = Date.now() - nextEpisodeArmTime;
    const diff = userInteractionSerial - nextEpisodeArmInteractionSerial;
    console.log(`[Viewer-Next] Checking comic next episode conditions. Elapsed: ${elapsed}ms, Serial Diff: ${diff}, Direction: ${lastScrollDirection}`);
    
    // 위로 스크롤 시 다음권 진행 취소
    if (lastScrollDirection === 'up') {
      clearNextEpisodeArm();
      return;
    }

    // 키보드 입력이거나 1회 이상 유저 인터랙션이 발생했거나 300ms 이상 경과 시 즉시 진행 허용
    if (diff < 1 && elapsed < 300) {
      return;
    }
    console.log(`[Viewer-Next] All conditions met! Triggering next episode.`);
  } else {
    // 키보드/터치 동작 등 신규 인터랙션 발생 시 즉시 진행
    const elapsed = Date.now() - nextEpisodeArmTime;
    const diff = userInteractionSerial - nextEpisodeArmInteractionSerial;
    if (diff < 1 && elapsed < 300) {
      return;
    }
  }

  clearNextEpisodeArm();
  executeNextEpisodeFetch(currentBookId);
}

/**
 * 2단계 Arming 검증을 건너뛰고 즉각 다음 에피소드를 조회하여 이동시킵니다.
 * 만화책 스크롤 최하단 감지나 수동 클릭 등에서 명시적인 동작이 감지되었을 때 직접 호출합니다.
 */
export function handleNextEpisodeDirect(currentBookId, forceModal = false) {
  if (nextEpisodeBusy || nextEpisodeModalOpen) {
    return;
  }
  clearNextEpisodeArm();
  executeNextEpisodeFetch(currentBookId, forceModal);
}

function executeNextEpisodeFetch(currentBookId, forceModal = false) {
  const now = Date.now();
  if (String(lastHandledBookId) === String(currentBookId) && now - lastHandledAt < 2500) {
    return;
  }
  lastHandledBookId = currentBookId;
  lastHandledAt = now;

  nextEpisodeBusy = true;
  if (noNextEpisodeAlertTimer) {
    clearTimeout(noNextEpisodeAlertTimer);
    noNextEpisodeAlertTimer = null;
  }
  const url = `/api/media/next-book?type=${state.currentLibraryType}&book_id=${currentBookId}`;

  fetch(url)
    .then(async res => {
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      return await res.json();
    })
    .then(data => {
      if (data.success && data.next_book) {
        const nextBook = data.next_book;
        if (String(nextBook.id) === String(currentBookId)) {
          console.warn('[Viewer-Next] next book id is same as current book id. skip transition.', {
            currentBookId,
            nextBookId: nextBook.id,
          });
          noNextEpisodeAlertTimer = setTimeout(() => {
            noNextEpisodeAlertTimer = null;
            alert(i18n.t('viewer.last_page_episode'));
          }, 200);
          return null;
        }
        if (noNextEpisodeAlertTimer) {
          clearTimeout(noNextEpisodeAlertTimer);
          noNextEpisodeAlertTimer = null;
        }
        // 사용자 경험 통일을 위해 설정값에 상관없이 모든 도서 포맷에서 항상 확인 팝업을 띄웁니다.
        const action = 'prompt';

        if (action === 'direct') {
          return triggerOpenNextBook(nextBook);
        } else {
          nextEpisodeModalOpen = true;
          showNextEpisodeModal(nextBook);
          return null;
        }
      } else {
        noNextEpisodeAlertTimer = setTimeout(() => {
          noNextEpisodeAlertTimer = null;
          alert(i18n.t('viewer.last_page_episode'));
        }, 350);
        return null;
      }
    })
    .catch(err => {
      console.error('[Viewer-Next] Failed to fetch next book details:', err);
      noNextEpisodeAlertTimer = setTimeout(() => {
        noNextEpisodeAlertTimer = null;
        alert(i18n.t('viewer.last_page'));
      }, 350);
    })
    .finally(() => {
      // For prompt mode, lock is released on confirm/cancel handlers.
      if (!nextEpisodeModalOpen) {
        nextEpisodeBusy = false;
      }
    });
}

function triggerOpenNextBook(nextBook) {
  if (!nextBook || !nextBook.id) {
    nextEpisodeBusy = false;
    nextEpisodeModalOpen = false;
    clearNextEpisodeArm();
    return;
  }

  // 1. 현재 열려 있는 뷰어를 닫고 다음 책으로 전환하여 깜빡임 루프를 방지합니다.
  //    전체화면 상태라면 해제하지 않고 그대로 유지한 채 다음 책을 엽니다.
  //    (해제 후 재요청 방식은 데스크톱에선 재진입 경로가 없어 풀리고, Android 등에선
  //     종료 전환 경쟁/제스처 만료로 새 요청이 무시되는 문제가 있었습니다.)
  const closePromise = closeMediaViewer(false, false, { keepFullscreen: true });

  // 2. 순환 참조 회피를 위해 viewer.js를 동적으로 임포트하여 다음 책 로드
  return Promise.resolve(closePromise)
    .then(() => import('./viewer.js'))
    .then(m => {
      m.openReader(
        nextBook.id,
        nextBook.file_format,
        nextBook.title,
        nextBook.pages_read || 0,
        nextBook.total_pages || 0
      );
    })
    .catch(err => {
      console.error('[Viewer-Next] Failed to open next book:', err);
      if (noNextEpisodeAlertTimer) {
        clearTimeout(noNextEpisodeAlertTimer);
        noNextEpisodeAlertTimer = null;
      }
    })
    .finally(() => {
      nextEpisodeBusy = false;
      nextEpisodeModalOpen = false;
      clearNextEpisodeArm();
    });
}

// 슬라이드(자동 진행)용: 확인 모달 없이 다음 권을 조회한다. 없으면 null.
export async function fetchNextBook(currentBookId) {
  const url = `/api/media/next-book?type=${state.currentLibraryType}&book_id=${currentBookId}`;
  const res = await fetch(url);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = await res.json();
  if (!data.success || !data.next_book) return null;
  if (String(data.next_book.id) === String(currentBookId)) return null;
  return data.next_book;
}

// 슬라이드(자동 진행)용: 조회해 둔 다음 권을 바로 연다 (전체화면 유지 포함, 일반 이어보기와 같은 경로).
export function openNextBook(nextBook) {
  if (nextEpisodeBusy || nextEpisodeModalOpen) return null;
  nextEpisodeBusy = true;
  return triggerOpenNextBook(nextBook);
}

function showNextEpisodeModal(nextBook) {
  const modal = document.getElementById('viewer-next-episode-modal');
  const titleEl = document.getElementById('viewer-next-episode-title');
  const confirmBtn = document.getElementById('viewer-next-episode-confirm-btn');
  const cancelBtn = document.getElementById('viewer-next-episode-cancel-btn');

  if (!modal) return;

  if (titleEl) {
    titleEl.textContent = `${i18n.t('viewer.next_episode', {title: nextBook.title})}`;
  }

  // 모달 활성화
  modal.style.display = 'flex';
  nextEpisodeModalOpen = true;

  if (confirmBtn) {
    setTimeout(() => {
      try { confirmBtn.focus(); } catch (err) {}
    }, 50);
  }

  // 버튼 이벤트 연결 (기존 리스너 중복 방지를 위한 단일화)
  confirmBtn.onclick = () => {
    modal.style.display = 'none';
    nextEpisodeModalOpen = false;
    triggerOpenNextBook(nextBook);
  };

  cancelBtn.onclick = () => {
    modal.style.display = 'none';
    nextEpisodeModalOpen = false;
    nextEpisodeBusy = false;
    clearNextEpisodeArm();
  };

  bindModalWheel(modal, confirmBtn, cancelBtn);
}

// Wheel on the "continue to next episode" modal: down = continue, up = close (keys already
// work here; the modal covers the page-turn hotspot, so the wheel did nothing).
// The modal usually opens in the middle of a wheel stream (the roll that hit the last page),
// so only a fresh gesture that starts after it opened counts; leftover momentum is ignored.
const MODAL_WHEEL_GESTURE_GAP_MS = 150;
const MODAL_WHEEL_DELTA = 50;

function bindModalWheel(modal, confirmBtn, cancelBtn) {
  let lastWheelAt = Date.now(); // a stream already running when the modal opened stays ignored
  let armed = false;
  let gestureDelta = 0;

  modal.onwheel = (e) => {
    e.preventDefault();
    const now = Date.now();
    const isNewGesture = now - lastWheelAt > MODAL_WHEEL_GESTURE_GAP_MS;
    lastWheelAt = now;
    if (isNewGesture) {
      armed = true;
      gestureDelta = 0;
    }
    if (!armed || !e.deltaY) return;

    const delta = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY;
    gestureDelta += delta;
    if (Math.abs(gestureDelta) < MODAL_WHEEL_DELTA) return;

    armed = false;
    if (gestureDelta > 0) {
      confirmBtn?.click();
    } else {
      cancelBtn?.click();
    }
  };
}
