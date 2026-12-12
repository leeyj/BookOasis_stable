// book_actions.js – 도서/시리즈 즐겨찾기 토글 및 재스캔 액션 핸들러
import { state } from '../state.js';
import * as api from '../api.js';
import { escapeHtml } from '../utils/html.js';

// 전역 작업 차단 로딩 오버레이 헬퍼 (대량 삭제/긴 비동기 작업용)
export function showGlobalLoadingSpinner(message = i18n.t('detail.spinner_processing')) {
  let overlay = document.getElementById('global-loading-overlay');
  if (!overlay) {
    overlay = document.createElement('div');
    overlay.id = 'global-loading-overlay';
    overlay.style.cssText = `
      position: fixed;
      top: 0;
      left: 0;
      width: 100vw;
      height: 100vh;
      background: rgba(15, 23, 42, 0.85);
      backdrop-filter: blur(8px);
      z-index: 99999;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      color: var(--app-text-primary);
      font-family: inherit;
      pointer-events: auto;
    `;
    overlay.innerHTML = `
      <div style="background: rgba(var(--app-panel-rgb), 0.95); padding: 2rem 2.5rem; border-radius: 16px; border: 1px solid rgba(var(--app-panel-border-rgb), 0.1); box-shadow: 0 25px 50px -12px rgba(0,0,0,0.5); text-align: center; max-width: 90vw; width: 400px;">
        <i class="lc lc-loader-circle lc-spin" style="font-size: 2.5rem; color: var(--app-accent); margin-bottom: 1.2rem;"></i>
        <div id="global-loading-overlay-msg" style="font-size: 1rem; font-weight: 600; color: var(--app-text-primary); line-height: 1.5; word-break: keep-all;">${escapeHtml(message)}</div>
        <div style="font-size: 0.8rem; color: var(--app-text-muted); margin-top: 0.8rem;">${i18n.t('detail.spinner_wait')}</div>
      </div>
    `;
    document.body.appendChild(overlay);
  } else {
    const msgEl = document.getElementById('global-loading-overlay-msg');
    if (msgEl) msgEl.innerText = message;
    overlay.style.display = 'flex';
  }
}

export function hideGlobalLoadingSpinner() {
  const overlay = document.getElementById('global-loading-overlay');
  if (overlay) {
    overlay.style.display = 'none';
  }
}

function collectDetailBookIds() {
  const cards = Array.from(document.querySelectorAll('.volume-card, .vol-grid-card'));
  const ids = cards
    .map((card) => parseInt(card.dataset.bookId, 10))
    .filter((id) => Number.isFinite(id) && id > 0);
  return Array.from(new Set(ids));
}

function collectDetailAudiobookContext() {
  const audiobookIds = Array.from(document.querySelectorAll('[data-audiobook-id]'))
    .map((el) => parseInt(el.getAttribute('data-audiobook-id'), 10))
    .filter((id) => Number.isFinite(id) && id > 0);

  const trackIds = Array.from(document.querySelectorAll('[data-track-id]'))
    .map((el) => parseInt(el.getAttribute('data-track-id'), 10))
    .filter((id) => Number.isFinite(id) && id > 0);

  const representativeId = parseInt(state.detailRepresentativeBookId, 10);
  const audiobookId = audiobookIds[0] || (Number.isFinite(representativeId) && representativeId > 0 ? representativeId : null);

  return {
    audiobookId,
    trackIds: Array.from(new Set(trackIds)),
  };
}

export async function toggleBookFavorite(event, bookId, nextStatus, seriesName, libraryId) {
  if (event) event.stopPropagation();
  const res = await window.toggleFavoriteAction(bookId, nextStatus);
  if (res && res.success) {
    const statusText = nextStatus === 1 ? i18n.t('modal.fav_added') : i18n.t('modal.fav_removed');
    if (typeof window.showToast === 'function') {
      window.showToast(i18n.t('modal.fav_status', {statusText: statusText}), 'success');
    }
    if (typeof window.openBookDetail === 'function') {
      window.openBookDetail(null, seriesName, libraryId, state.detailRepresentativeBookId, state.detailDisplayTitle);
    }
  } else {
    if (typeof window.showToast === 'function') {
      window.showToast(i18n.t('modal.fav_fail'), 'error');
    } else {
      alert(i18n.t('modal.fav_fail'));
    }
  }
}

export async function toggleSeriesFavorite(event, seriesName, currentStatus, libraryId) {
  if (event) event.stopPropagation();
  try {
    // 시리즈명 기준 단건 토글 API를 직접 호출한다(오디오북/영상은 시리즈=단일 엔티티라
    // 개별 항목을 순회하며 잘못된 id로 토글하던 예전 로직을 제거 - 일반 도서도 서버가
    // 시리즈에 속한 도서 전체를 한 번에 처리하므로 N번 호출이 필요 없다).
    const nextStatus = currentStatus === 1 ? 0 : 1;
    const data = await api.toggleSeriesFavorite(state.currentLibraryType, seriesName, nextStatus === 1, libraryId);
    if (data.success) {
      const statusText = nextStatus === 1 ? i18n.t('modal.fav_added') : i18n.t('modal.fav_removed');
      if (typeof window.showToast === 'function') {
        window.showToast(i18n.t('modal.series_fav_status', {seriesName: seriesName, statusText: statusText}), 'success');
      }
      if (typeof window.openBookDetail === 'function') {
        window.openBookDetail(null, seriesName, libraryId, state.detailRepresentativeBookId, state.detailDisplayTitle);
      }
    } else {
      if (typeof window.showToast === 'function') {
        window.showToast(i18n.t('modal.series_fav_fail'), 'error');
      } else {
        alert(i18n.t('modal.series_fav_fail'));
      }
    }
  } catch (err) {
    console.error('시리즈 즐겨찾기 토글 실패:', err);
    if (typeof window.showToast === 'function') {
      window.showToast(i18n.t('modal.series_fav_fail'), 'error');
    } else {
      alert(i18n.t('modal.series_fav_fail'));
    }
  }
}

export async function rescanBook(event, bookId, seriesName, libraryId) {
  if (event) event.stopPropagation();

  // interactions.js가 document에 위임된 클릭 리스너를 쓰기 때문에 event.currentTarget은
  // 항상 document이지 실제로 클릭한 버튼이 아니다(위임 구조로 바뀌기 전 코드가 그대로 남아있던
  // 버그) — 클릭된 실제 지점에서 가장 가까운 버튼을 직접 찾는다.
  const btn = (event.target && typeof event.target.closest === 'function' && event.target.closest('button')) || event.currentTarget;
  const originalHtml = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<i class="lc lc-loader-circle lc-spin"></i> ${i18n.t('modal.scanning')}`;

  try {
    const formData = new FormData();
    formData.append('type', state.currentLibraryType);

    const res = await fetch(`/api/media/books/${bookId}/scan`, {
      method: 'POST',
      body: formData
    });
    const data = await res.json();

    if (data.success) {
      if (typeof window.showToast === 'function') {
        window.showToast(i18n.t('modal.scan_done'), 'success');
      }
      setTimeout(() => {
        if (typeof window.openBookDetail === 'function') {
          window.openBookDetail(null, seriesName, libraryId, state.detailRepresentativeBookId, state.detailDisplayTitle);
        }
      }, 1000);
    } else {
      btn.disabled = false;
      btn.innerHTML = originalHtml;
      if (typeof window.showToast === 'function') {
        window.showToast(i18n.t('modal.scan_fail', {error: data.error || ''}), 'error');
      } else {
        alert(i18n.t('modal.scan_fail', {error: data.error || ''}));
      }
    }
  } catch (err) {
    console.error('[rescanBook] 오류:', err);
    btn.disabled = false;
    btn.innerHTML = originalHtml;
    if (typeof window.showToast === 'function') {
      window.showToast(i18n.t('detail.server_comm_error'), 'error');
    }
  }
}

export async function rescanMissingBooks(event, seriesName, libraryId) {
  if (event) event.stopPropagation();

  // interactions.js가 document에 위임된 클릭 리스너를 쓰기 때문에 event.currentTarget은
  // 항상 document이지 실제로 클릭한 버튼이 아니다(위임 구조로 바뀌기 전 코드가 그대로 남아있던
  // 버그) — 클릭된 실제 지점에서 가장 가까운 버튼을 직접 찾는다.
  const btn = (event.target && typeof event.target.closest === 'function' && event.target.closest('button')) || event.currentTarget;
  const originalHtml = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<i class="lc lc-loader-circle lc-spin"></i> ${i18n.t('modal.scanning')}`;

  try {
    const missingCards = Array.from(document.querySelectorAll('.volume-card[data-page-missing="1"]'));
    const bookIds = missingCards
      .map(card => parseInt(card.dataset.bookId, 10))
      .filter(id => !Number.isNaN(id));

    if (bookIds.length === 0) {
      if (typeof window.showToast === 'function') {
        window.showToast(i18n.t('detail.no_missing_page_books'), 'info');
      }
      btn.disabled = false;
      btn.innerHTML = originalHtml;
      return;
    }

    const errors = [];
    for (const bookId of bookIds) {
      try {
        const res = await api.scanSingleBook(state.currentLibraryType, bookId);
        if (!res.success) {
          errors.push(`ID:${bookId} ${res.error || 'unknown error'}`);
        }
      } catch (scanErr) {
        errors.push(`ID:${bookId} ${scanErr.message || scanErr}`);
      }
    }

    if (errors.length === 0) {
      if (typeof window.showToast === 'function') {
        window.showToast(i18n.t('modal.scan_done'), 'success');
      }
      setTimeout(() => {
        if (typeof window.openBookDetail === 'function') {
          window.openBookDetail(null, seriesName, libraryId, state.detailRepresentativeBookId, state.detailDisplayTitle);
        }
      }, 1000);
    } else {
      btn.disabled = false;
      btn.innerHTML = originalHtml;
      const message = i18n.t('modal.scan_fail', {error: errors.join('; ')});
      if (typeof window.showToast === 'function') {
        window.showToast(message, 'error');
      } else {
        alert(message);
      }
    }
  } catch (err) {
    console.error('[rescanMissingBooks] 오류:', err);
    btn.disabled = false;
    btn.innerHTML = originalHtml;
    if (typeof window.showToast === 'function') {
      window.showToast(i18n.t('detail.server_comm_error'), 'error');
    }
  }
}

export async function rescanSeries(event, seriesName, libraryId) {
  if (event) event.stopPropagation();

  // interactions.js가 document에 위임된 클릭 리스너를 쓰기 때문에 event.currentTarget은
  // 항상 document이지 실제로 클릭한 버튼이 아니다(위임 구조로 바뀌기 전 코드가 그대로 남아있던
  // 버그) — 클릭된 실제 지점에서 가장 가까운 버튼을 직접 찾는다.
  const btn = (event.target && typeof event.target.closest === 'function' && event.target.closest('button')) || event.currentTarget;
  const originalHtml = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<i class="lc lc-loader-circle lc-spin"></i> ${i18n.t('modal.scanning')}`;

  try {
    // 오디오북 상세에는 권 카드가 없다 - 상세에 떠 있는 오디오북 한 권(폴더)을 재스캔한다
    const audiobookId = state.currentLibraryType === 'audiobook' ? collectDetailAudiobookContext().audiobookId : null;
    const bookIds = audiobookId ? [audiobookId] : collectDetailBookIds();

    if (bookIds.length === 0) {
      if (typeof window.showToast === 'function') {
        window.showToast(i18n.t('detail.no_books_to_rescan'), 'info');
      }
      btn.disabled = false;
      btn.innerHTML = originalHtml;
      return;
    }

    const errors = [];
    for (const bookId of bookIds) {
      try {
        const res = await api.scanSingleBook(state.currentLibraryType, bookId);
        if (!res.success) {
          errors.push(`ID:${bookId} ${res.error || 'unknown error'}`);
        }
      } catch (scanErr) {
        errors.push(`ID:${bookId} ${scanErr.message || scanErr}`);
      }
    }

    if (errors.length === 0) {
      if (typeof window.showToast === 'function') {
        window.showToast(i18n.t('modal.scan_done'), 'success');
      }
      setTimeout(() => {
        if (typeof window.openBookDetail === 'function') {
          window.openBookDetail(null, seriesName, libraryId, state.detailRepresentativeBookId, state.detailDisplayTitle);
        }
      }, 1000);
    } else {
      btn.disabled = false;
      btn.innerHTML = originalHtml;
      const message = i18n.t('modal.scan_fail', {error: errors.join('; ')});
      if (typeof window.showToast === 'function') {
        window.showToast(message, 'error');
      } else {
        alert(message);
      }
    }
  } catch (err) {
    console.error('[rescanSeries] 오류:', err);
    btn.disabled = false;
    btn.innerHTML = originalHtml;
    if (typeof window.showToast === 'function') {
      window.showToast(i18n.t('detail.server_comm_error'), 'error');
    }
  }
}

export async function markSeriesCompleted(event, seriesName, libraryId) {
  if (event) event.stopPropagation();

  // interactions.js가 document에 위임된 클릭 리스너를 쓰기 때문에 event.currentTarget은
  // 항상 document이지 실제로 클릭한 버튼이 아니다(위임 구조로 바뀌기 전 코드가 그대로 남아있던
  // 버그) — 클릭된 실제 지점에서 가장 가까운 버튼을 직접 찾는다.
  const btn = (event.target && typeof event.target.closest === 'function' && event.target.closest('button')) || event.currentTarget;
  const originalHtml = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<i class="lc lc-loader-circle lc-spin"></i> ${i18n.t('detail.marking_completed')}`;

  try {
    const isAudiobook = state.currentLibraryType === 'audiobook';
    const bookIds = isAudiobook ? [] : collectDetailBookIds();
    const audioContext = isAudiobook ? collectDetailAudiobookContext() : { audiobookId: null, trackIds: [] };
    const hasTarget = isAudiobook
      ? (Number.isFinite(audioContext.audiobookId) && audioContext.audiobookId > 0)
      : (bookIds.length > 0);

    if (!hasTarget) {
      if (typeof window.showToast === 'function') {
        window.showToast(i18n.t('detail.no_books_to_mark_completed'), 'info');
      }
      btn.disabled = false;
      btn.innerHTML = originalHtml;
      return;
    }

    const confirmed = window.confirm(i18n.t('detail.confirm_mark_series_completed'));
    if (!confirmed) {
      btn.disabled = false;
      btn.innerHTML = originalHtml;
      return;
    }

    const res = await api.markSeriesAsCompleted(state.currentLibraryType, bookIds, {
      audiobook_id: audioContext.audiobookId,
      track_ids: audioContext.trackIds,
    });
    if (res && res.success) {
      if (typeof window.showToast === 'function') {
        const count = res.updated_count || 0;
        const message = isAudiobook
          ? i18n.t('detail.mark_audiobook_completed_done', { count })
          : i18n.t('detail.mark_series_completed_done', { count });
        window.showToast(message, 'success');
      }
      setTimeout(() => {
        if (typeof window.openBookDetail === 'function') {
          window.openBookDetail(null, seriesName, libraryId, state.detailRepresentativeBookId, state.detailDisplayTitle);
        }
      }, 600);
    } else {
      btn.disabled = false;
      btn.innerHTML = originalHtml;
      const message = (res && res.error) ? res.error : i18n.t('detail.mark_series_completed_fail');
      if (typeof window.showToast === 'function') {
        window.showToast(message, 'error');
      } else {
        alert(message);
      }
    }
  } catch (err) {
    console.error('[markSeriesCompleted] 오류:', err);
    btn.disabled = false;
    btn.innerHTML = originalHtml;
    if (typeof window.showToast === 'function') {
      window.showToast(i18n.t('detail.mark_series_completed_fail'), 'error');
    }
  }
}

// "모두 완독처리"의 반대 동작 - 시리즈 전체(오디오북은 해당 작품)의 진행 기록을 지운다.
// 백엔드는 도서 메뉴의 "이 시리즈 전체를 읽지 않은 상태로 변경"과 같은 /api/media/unread를 쓴다.
export async function markSeriesUnread(event, seriesName, libraryId) {
  if (event) event.stopPropagation();

  const btn = (event && event.target && typeof event.target.closest === 'function' && event.target.closest('button')) || null;
  const originalHtml = btn ? btn.innerHTML : '';
  const restoreBtn = () => {
    if (!btn) return;
    btn.disabled = false;
    btn.innerHTML = originalHtml;
  };

  const isAudiobook = state.currentLibraryType === 'audiobook';
  // 오디오북은 시리즈명(제목) 매칭 대신 상세에 떠 있는 작품 ID로 정확히 지운다
  const audioContext = isAudiobook ? collectDetailAudiobookContext() : { audiobookId: null };
  const representativeId = parseInt(state.detailRepresentativeBookId, 10);
  const targetBookId = isAudiobook
    ? audioContext.audiobookId
    : (collectDetailBookIds()[0] || (Number.isFinite(representativeId) && representativeId > 0 ? representativeId : null));

  if (!targetBookId || (!isAudiobook && (!seriesName || libraryId === ''))) {
    window.showToast?.(i18n.t('detail.no_books_to_mark_unread'), 'info');
    return;
  }

  if (!window.confirm(i18n.t(isAudiobook ? 'detail.confirm_mark_audiobook_unread' : 'detail.confirm_mark_series_unread'))) {
    return;
  }

  if (btn) {
    btn.disabled = true;
    btn.innerHTML = `<i class="lc lc-loader-circle lc-spin"></i> ${i18n.t('detail.marking_unread')}`;
  }

  try {
    const res = await api.markBookAsUnread(state.currentLibraryType, targetBookId, isAudiobook
      ? { scope: 'book' }
      : { scope: 'series', seriesName, libraryId });
    if (res && res.success) {
      const message = isAudiobook
        ? i18n.t('detail.mark_audiobook_unread_done')
        : i18n.t('detail.mark_series_unread_done', { count: res.affected_count || 0 });
      window.showToast?.(message, 'success');
      setTimeout(() => {
        window.openBookDetail?.(null, seriesName, libraryId, state.detailRepresentativeBookId, state.detailDisplayTitle);
      }, 600);
    } else {
      restoreBtn();
      window.showToast?.((res && res.error) ? res.error : i18n.t('detail.mark_series_unread_fail'), 'error');
    }
  } catch (err) {
    console.error('[markSeriesUnread] 오류:', err);
    restoreBtn();
    window.showToast?.(i18n.t('detail.mark_series_unread_fail'), 'error');
  }
}
