// ui.js – UI 렌더링 및 그리드 함수들
import { state } from './state.js';
import { effectiveGroupMode } from './video_grid_mode.js';
import { openBookDetail } from './modal.js';
import { openReader } from './reader_loader.js';
import { showToast } from './view_manager.js';
import { buildFallbackCoverUrl, getBookCoverSrc, buildTextCoverDataUri, coverAlignToObjectPosition } from './cover_fallback.js';
import { stripLeadingBracketTags, middleTruncateTitle } from './series_display.js';
import { coverRatioAttr } from './utils/cover_ratio.js';
import { initGridPruning, resetGridPruning, notifyCardsAppended, notifyCardsPrepended } from './grid_pruning.js';
import { clearBookSelection, syncBookSelectionCard } from './book_selection.js';
import {
  readNextFavoriteStatus, applyFavoriteState, snapshotFavoriteState, restoreFavoriteState,
  isFavoritePending, setFavoritePending,
} from './favorite_toggle.js';
import './scan_activity_status.js';
import './account_menu.js';
import './category_info_popover.js';
import './tts_progress_listener.js';

// 커버 이미지가 (플레이스홀더 → 실제 src로) 로드 완료되면 .is-loaded를 붙여 CSS로 fade-in한다.
// 실제 로딩 시간은 그대로지만, 뚝뚝 끊기듯 팍 나타나는 대신 부드럽게 나타나서 "계속 로딩
// 중"으로 보이는 체감을 줄인다. 캐시 히트로 이미 로드가 끝난 상태(imgEl.complete)라면
// load 이벤트가 다시 안 오므로 즉시 처리한다.
function markCoverLoaded(imgEl) {
  imgEl.classList.add('is-loaded');
}
function wireCoverFadeIn(imgEl) {
  if (imgEl.complete && imgEl.naturalWidth > 0) {
    markCoverLoaded(imgEl);
    return;
  }
  imgEl.addEventListener('load', () => markCoverLoaded(imgEl), { once: true });
}

// 지연 로딩을 위한 단일 싱글톤 IntersectionObserver 인스턴스
const lazyImageObserver = ('IntersectionObserver' in window)
  ? new IntersectionObserver((entries, observer) => {
    entries.forEach((entry) => {
      if (entry.isIntersecting) {
        const lazyImage = entry.target;
        if (lazyImage.dataset.src) {
          // 주의: src를 먼저 바꾼 뒤 wireCoverFadeIn을 걸어야 한다. 순서가 바뀌면
          // wireCoverFadeIn이 아직 플레이스홀더(1x1 GIF, 항상 즉시 complete) 기준으로
          // "이미 로드됨"을 감지해 is-loaded를 바로 붙여버리고, 정작 실제 커버 이미지의
          // load/error에는 아무 리스너도 안 걸리는 상태가 된다 - 이 경우 실제 이미지가
          // 느리게 뜨거나 실패하면 카드가 계속 빈 배경(검은색 계열)으로 남는다.
          lazyImage.src = lazyImage.dataset.src;
          lazyImage.removeAttribute('data-src');
          wireCoverFadeIn(lazyImage);
        }
        observer.unobserve(lazyImage);
      }
    });
  }, {
    // 200px -> 100px: 동시에 뷰포트 근처로 들어오는 이미지 수를 줄여 디코드 스파이크를
    // 낮추는 방향으로 조정 (bookoasis_kavita_performance_improvement_proposal.txt #10, A/B 튜닝)
    rootMargin: '100px 0px',
    threshold: 0.01
  })
  : null;

// 카드마다 개별로 addEventListener를 붙이는 대신, document에 한 번만 등록해 클릭/터치 시점에
// event.target.closest()로 실제 카드를 찾아 그 카드가 들고 있는 핸들러(_onClick 등, createBookCard
// 참고)를 호출한다. 카드가 무한 스크롤로 아무리 쌓여도 실제 리스너 수는 늘어나지 않는다.
let cardEventDelegationBound = false;
function initCardEventDelegation() {
  if (cardEventDelegationBound || typeof document === 'undefined') return;
  cardEventDelegationBound = true;

  document.addEventListener('click', (e) => {
    const resumeBtn = e.target.closest('.btn-resume-series');
    if (resumeBtn) {
      resumeBtn._onClick?.(e);
      return;
    }
    const infoBtn = e.target.closest('[data-role="card-info-toggle"]');
    if (infoBtn) {
      e.preventDefault();
      e.stopPropagation();
      import('./card_info_menu.js').then((m) => m.toggleCardInfoMenu(infoBtn));
      return;
    }
    const favBtn = e.target.closest('[data-role="card-favorite-toggle"]');
    if (favBtn) {
      favBtn._onClick?.(e);
      return;
    }
    const card = e.target.closest('.book-card');
    if (card) card._onClick?.(e);
  });

  document.addEventListener('pointerdown', (e) => {
    const card = e.target.closest('.book-card');
    if (card) card._onPointerDown?.(e);
  });

  document.addEventListener('pointerup', (e) => {
    const card = e.target.closest('.book-card');
    if (card) card._onPointerUp?.(e);
  });

  document.addEventListener('contextmenu', (e) => {
    const card = e.target.closest('.book-card');
    if (card) card._onContextMenu?.(e);
  });

  document.addEventListener('touchstart', (e) => {
    const card = e.target.closest('.book-card');
    if (card) card._onTouchStart?.(e);
  }, { passive: true });

  document.addEventListener('touchmove', (e) => {
    const card = e.target.closest('.book-card');
    if (card) card._onTouchMove?.(e);
  }, { passive: true });

  document.addEventListener('touchend', (e) => {
    const card = e.target.closest('.book-card');
    if (card) card._onTouchEnd?.(e);
  });

  document.addEventListener('touchcancel', (e) => {
    const card = e.target.closest('.book-card');
    if (card) card._onTouchCancel?.(e);
  });
}
initCardEventDelegation();



function normalizeBookTitle(item) {
  let title = item.title || '';
  const fmt = (item.file_format || '').toLowerCase();
  const filePath = item.file_path || '';

  if (fmt === 'imgdir') {
    if (!title || title === '__folder__') {
      const normalized = filePath
        .replace(/\\/g, '/')
        .replace(/\/+$/, '')
        .replace(/\/__folder__\.imgdir$/i, '');
      const segments = normalized.split('/').filter(Boolean);
      if (segments.length > 0) {
        title = segments[segments.length - 1];
      }
    }
  }

  return title;
}

function resolveCardDisplayTitle(item, showVolumeCount) {
  if (item.series_alias) {
    return item.series_alias;
  }
  if (item.display_name) {
    return item.display_name;
  }
  const rawNormalizedTitle = String(normalizeBookTitle(item) || '').trim();
  const rawRepresentativeTitle = String(item.representative_title || '').trim();
  const rawSeriesName = String(item.series_name || '').trim();
  const rawAnchorDir = String(item.anchor_dir || '').trim();
  const normalizedTitle = stripLeadingBracketTags(rawNormalizedTitle);
  const representativeTitle = stripLeadingBracketTags(rawRepresentativeTitle);
  const seriesName = stripLeadingBracketTags(rawSeriesName);
  let anchorDirTitle = '';
  if (rawAnchorDir) {
    const normalizedDir = rawAnchorDir.replace(/\\/g, '/').replace(/\/+$/, '');
    const segments = normalizedDir.split('/').filter(Boolean);
    if (segments.length > 0) {
      anchorDirTitle = stripLeadingBracketTags(segments[segments.length - 1]);
    }
  }
  // Single-volume groups should open detail with the actual title, not author-like series labels.
  const bookCount = parseInt(item.book_count, 10) || 0;
  if (showVolumeCount && bookCount === 1) {
    if (anchorDirTitle) {
      return anchorDirTitle;
    }

    if (rawRepresentativeTitle && seriesName) {
      const escapedSeries = seriesName.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      const bracketPrefix = new RegExp(`^\\[\\s*${escapedSeries}\\s*\\]\\s*(.+)$`, 'i');
      const match = rawRepresentativeTitle.match(bracketPrefix);
      if (match && match[1] && match[1].trim()) {
        const extracted = stripLeadingBracketTags(match[1].trim());
        if (extracted) return extracted;
      }
    }

    const looksLikeFileLabel = /(^\d{1,4}\s*[-_.]\s*\d|\[(txt|epub|pdf|cbz|zip)\]\s*$|\.(txt|epub|pdf|cbz|zip)\s*$)/i
      .test(rawRepresentativeTitle);
    if (looksLikeFileLabel && seriesName) {
      return seriesName;
    }

    return representativeTitle || seriesName || normalizedTitle;
  }
  return seriesName || representativeTitle || normalizedTitle;
}


/**
 * ────────────────────────────────────────────────────────
 * 📌 공통 도서 카드 엘리먼트 생성기 (Kavita 스타일 컴포넌트)
 * ────────────────────────────────────────────────────────
 * @param {Object} item - 도서 또는 시리즈 데이터 객체
 * @param {Object} options - 카드별 렌더링 분기 옵션
 * @param {boolean} options.showProgress - 진행률(퍼센트) 배지 노출 여부
 * @param {boolean} options.showVolumeCount - 권수 배지 노출 여부
 * @param {string} options.markUnreadScope - 읽지 않음 처리 범위 ('book' 또는 'series')
 * @param {boolean} options.isNew - 신규 도서 서브텍스트 노출 여부
 * @param {string} options.actionTitle - 책 모양 버튼 툴팁 타이틀
 * @param {function} options.onPrimaryClick - 카드 본체 클릭 핸들러 (e, item)
 * @param {function} options.onActionClick - 책 아이콘(바로보기) 클릭 핸들러 (e, item)
 * @returns {HTMLElement} 생성된 카드 DOM 객체
 */
export function createBookCard(item, options = {}) {
  // 전체보기/즐겨찾기/최근/대시보드는 현재 선택된 라이브러리 타입(state.currentLibraryType) 문맥
  // 안에서만 렌더링되어 그리드 내 항목 타입이 항상 동일하므로(도서/오디오북/영상강좌가 한 그리드에
  // 섞이지 않음), item 필드 추정 대신 전역 상태로 영상강좌 여부를 판별하는 것이 안전하다.
  // total_tracks(트랙 수)만으로는 오디오북과 구분이 안 돼 예전엔 영상이 오디오북으로 오인되었다.
  const isVideo = options.isVideo === true || state.currentLibraryType === 'video';

  const card = document.createElement('div');
  card.className = 'book-card';
  if (isVideo) card.dataset.role = 'video-course-card';
  // 영상강좌는 항상 16:9 강제, 그 외(일반/성인/오디오북)는 카테고리별 커버 비율 설정을 따른다
  card.dataset.coverRatio = isVideo ? '16-9' : coverRatioAttr(state.currentLibraryAspectRatio);
  card.dataset.bookId = item.id || item.representative_book_id || '';
  card.dataset.coverAlign = item.cover_align || 'center';
  if (item.is_author_group) card.dataset.isAuthorGroup = '1';

  const fmt = String(item.file_format || '').toLowerCase();
  card.dataset.fileFormat = fmt;
  const hasTrackCount = Number(item.total_tracks || 0) > 0;
  const isAudiobook = !isVideo && (
    ['audiobook', 'audio', 'mp3', 'm4a', 'm4b', 'flac', 'aac', 'wav', 'ogg', 'opus'].includes(fmt) ||
    hasTrackCount ||
    item.audiobook_id !== undefined
  );
  const isMarkedCompleted = Number(item.is_completed) === 1;
  const hasUnfinishedSiblings = Number(item.has_unfinished_siblings) === 1;
  const totalPages = Number(item.total_pages || 0);
  const pagesRead = Number(item.pages_read || 0);
  const isPageCountComplete = !isVideo && !isAudiobook && totalPages > 0 && pagesRead >= totalPages;
  const readingIsComplete = isMarkedCompleted || isPageCountComplete;
  const showResumeAction = options.showAction !== false && (!readingIsComplete || hasUnfinishedSiblings);
  const coverFormat = isVideo ? 'video' : (isAudiobook ? 'audiobook' : item.file_format);

  const rawSeriesName = String(item.series_name || '').trim();
  const displayTitle = resolveCardDisplayTitle(item, options.showVolumeCount);
  card.dataset.title = displayTitle;
  card.dataset.markUnreadScope = options.markUnreadScope || 'book';
  // 도서 메뉴에서 "읽지 않은 상태로 변경"/"읽은 상태로 변경" 라벨을 토글하는 데 사용
  card.dataset.hasProgress = (readingIsComplete || pagesRead > 0) ? '1' : '0';
  card.dataset.isCompleted = readingIsComplete ? '1' : '0';
  card.dataset.seriesName = rawSeriesName;
  card.dataset.libraryId = item.library_id ?? '';
  card.dataset.bookCount = parseInt(item.book_count, 10) || 1;

  // 제목 감추기(넷플릭스 스타일)는 일반/성인 도서 카드 전용 기능
  const isBookCard = !isVideo && !isAudiobook;
  // 홈 대시보드 줄(최근 읽은/신규 추가)은 options.hideTitle로 형식과 상관없이 표지만 (마우스를 올리면 제목)
  const shouldHideTitle = !!options.hideTitle || (isBookCard && !!state.currentLibraryHideTitles);
  if (shouldHideTitle) {
    card.classList.add('book-card--hide-title');
    card.title = displayTitle;
  }
  const fallbackCoverSrc = buildFallbackCoverUrl({
    title: displayTitle,
    format: coverFormat,
    seed: item.id || item.representative_book_id || item.file_path || displayTitle
  });
  const coverSrc = getBookCoverSrc({
    coverImage: item.cover_image,
    title: displayTitle,
    format: coverFormat,
    seed: item.id || item.representative_book_id || item.file_path || displayTitle
  });
  const useLazyLoad = options.lazyLoad !== false;
  const shouldHideCover = !!state.currentLibraryHideCovers;

  // 1. 공통 카드 클릭 핸들러 (아이콘 및 별 클릭 분기, Swiper/가로 스크롤 드래그 삼킴 안전대책)
  let lastClickTime = 0;
  const handlePrimaryClick = (e) => {
    const now = Date.now();
    if (now - lastClickTime < 200) return; // 중복 호출 방지
    lastClickTime = now;

    if (e.target.closest('.btn-resume-series') || e.target.closest('.btn-card-fav-toggle') || e.target.closest('.btn-card-info-toggle') || e.target.closest('.book-card-select-toggle')) {
      return;
    }
    console.log('[BookCard] Triggering handlePrimaryClick!', item);
    if (typeof options.onPrimaryClick === 'function') {
      options.onPrimaryClick(e, item);
    }
  };

  // 카드별로 addEventListener를 직접 걸지 않고, 아래 initCardEventDelegation()이 등록한
  // document 레벨 위임 리스너가 event.target.closest('.book-card')로 찾은 카드에서 이
  // 프로퍼티를 호출한다. 카드가 계속 append되어도 실제 리스너 수는 늘지 않는다.
  card._onClick = handlePrimaryClick;

  let pointerStartX = 0;
  let pointerStartY = 0;
  card._onPointerDown = (e) => {
    if (e.button !== 0 || e.target.closest('.book-card-select-toggle') || e.ctrlKey || e.metaKey || e.shiftKey) return;
    pointerStartX = e.clientX;
    pointerStartY = e.clientY;
  };
  card._onPointerUp = (e) => {
    if (e.button !== 0 || e.target.closest('.book-card-select-toggle') || e.ctrlKey || e.metaKey || e.shiftKey) return;
    const diffX = Math.abs(e.clientX - pointerStartX);
    const diffY = Math.abs(e.clientY - pointerStartY);
    if (diffX < 8 && diffY < 8) {
      handlePrimaryClick(e);
    }
  };

  // 썸네일 상단 오버레이 메타(진행률/권수 배지)는 중복 노출 방지를 위해 숨김 처리
  const badgeHtml = '';

  // 제목 하단 메타 텍스트는 유지 (이어읽기/신규/오디오/영상 정보)
  let subTextHtml = '';
  if (isVideo) {
    const episodes = (item.total_tracks !== undefined && Number(item.total_tracks) > 0)
      ? Number(item.total_tracks)
      : ((item.book_count !== undefined && Number(item.book_count) > 0) ? Number(item.book_count) : 0);
    subTextHtml = episodes > 0
      ? `<p class="book-card-sub-video"><i class="lc lc-clapperboard"></i> ${i18n.t('book_list.video_episodes', { n: episodes })}</p>`
      : '';
  } else if (isAudiobook) {
    const chapters = (item.total_tracks !== undefined && Number(item.total_tracks) > 0)
      ? Number(item.total_tracks)
      : ((item.book_count !== undefined && Number(item.book_count) > 0) ? Number(item.book_count) : (Number(item.total_pages) || 1));
    subTextHtml = `<p class="book-card-sub-audio"><i class="lc lc-headphones"></i> ${chapters}</p>`;
  } else if (item.pages_read > 0 && options.showProgress && (!readingIsComplete || hasUnfinishedSiblings)) {
    subTextHtml = `<p class="book-card-sub-progress">${i18n.t('dashboard.continue_reading', { pages: item.pages_read })}</p>`;
  }

  // 표지 아래쪽 진행 막대 (제목을 감춘 카드에서 "얼마나 읽었나"를 보여준다). 퍼센트를 알 수 있을 때만:
  // EPUB은 pages_read가 퍼센트, 페이지 수를 아는 형식(만화/PDF)은 비율, 완독은 100.
  // TXT(전체 페이지 모름)·오디오북·영상은 퍼센트를 알 수 없어 그리지 않는다 - 마우스를 올리면 이어읽기 정보가 나온다.
  let progressBarHtml = '';
  if (options.showProgress && !isVideo && !isAudiobook) {
    let pct = null;
    if (readingIsComplete && !hasUnfinishedSiblings) pct = 100;
    else if (String(fmt) === 'epub' && pagesRead > 0) pct = pagesRead;
    else if (totalPages > 0 && pagesRead > 0) pct = (pagesRead / totalPages) * 100;
    if (pct !== null) {
      const width = Math.max(2, Math.min(100, Math.round(pct)));
      progressBarHtml = `<div class="book-card-progress" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${width}"><span style="width: ${width}%;"></span></div>`;
    }
  }

  // 4. 즐겨찾기 버튼 구성
  const isFav = item.is_favorite === 1;
  const favIconClass = isFav ? 'fa-solid fa-star' : 'lc lc-star';
  const favoriteTargetName = rawSeriesName || displayTitle;
  const favBtnHtml = `
    <button class="btn-card-fav-toggle ${isFav ? 'active' : ''}" title="${i18n.t('detail.toggle_fav_book')}" data-role="card-favorite-toggle" data-favorite-name="${favoriteTargetName.replace(/"/g, '&quot;')}" data-book-id="${item.id || ''}" data-next-status="${isFav ? 0 : 1}">
      <i class="${favIconClass}"></i>
    </button>
  `;

  // 관리자 전용 정보 버튼(도서경로/카테고리/추가일/포맷). 메뉴는 클릭 때 지연 생성/조회한다.
  // 도서 카드(오디오북/영상 제외)만, 작가별 모음 카드는 대상이 아니다.
  const currentUser = state.currentUser || window.currentUser || {};
  const isAdminUser = String(currentUser.role || '').trim().toLowerCase() === 'admin';
  const infoBtnHtml = (isAdminUser && isBookCard && !item.is_author_group && card.dataset.bookId)
    ? `<button type="button" class="btn-card-info-toggle" data-role="card-info-toggle" title="${i18n.t('card_info.title')}" aria-label="${i18n.t('card_info.title')}"><i class="lc lc-info" aria-hidden="true"></i></button>`
    : '';

  const lazyPlaceholder = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";
  const imgSrc = shouldHideCover ? fallbackCoverSrc : (useLazyLoad ? lazyPlaceholder : coverSrc);
  const imgDataSrcAttr = (!shouldHideCover && useLazyLoad) ? `data-src="${coverSrc}"` : '';
  // 최초 렌더링 시 화면에 바로 보이는 앞쪽 카드만 브라우저에 "먼저 받아와" 힌트를 준다
  // (appendBooksGrid의 highPriorityCount 참고). 무한 스크롤로 뒤에 붙는 카드는 화면 밖이라 해당 없음.
  const fetchPriorityAttr = options.imagePriority ? ` fetchpriority="${options.imagePriority}"` : '';
  // 작가별 모음 카드는 여러 시리즈의 대표 커버가 섞여 있어 단일 book의 정렬값을 적용하지 않음
  const coverObjectPositionStyle = item.is_author_group ? '' : ` style="object-position: ${coverAlignToObjectPosition(item.cover_align)} center;"`;

  // 5. 메타데이터 잠금 배지 구성 (커버 좌측 하단 녹색 자물쇠 아이콘)
  let lockedBadgeHtml = '';
  if (item.metadata_locked === 1 || item.metadata_locked === '1') {
    lockedBadgeHtml = `
      <div class="book-card-locked-badge" title="${i18n.t('book_list.metadata_locked')}">
        <i class="lc lc-lock"></i>
      </div>
    `;
  }

  // 그리드 카드의 메타데이터 미연결 표시는 v2.7.0에서 제거됨 - 카드가 빽빽하게
  // 늘어선 그리드에서는 시각적 잡음이 너무 컸다. 상세화면 헤더(detail/header_view.js)에서만 표시.
  const audiobookCompletedDotHtml = (isAudiobook || isVideo) && Number(item.is_completed) === 1
    ? `<span class="book-card-audiobook-completed" title="${i18n.t('detail.audiobook_completed')}" aria-label="${i18n.t('detail.audiobook_completed')}"></span>`
    : '';

  // 최근 추가 배지(커버 우측 하단): 새 작품이면 NEW, 기존 연재 시리즈에 권이 더해졌으면 +N권.
  // 서버(SeriesService.annotate_recent_additions)가 목록 응답에만 recent_added_count를 붙인다.
  const recentAddedCount = Number(item.recent_added_count || 0);
  let recentBadgeHtml = '';
  if (isBookCard && recentAddedCount > 0) {
    const days = Number(item.recent_window_days || 7);
    const isNewSeries = item.is_new_series === true;
    const label = isNewSeries
      ? i18n.t('book_list.badge_new')
      : i18n.t('book_list.badge_added', { count: recentAddedCount });
    const tip = isNewSeries
      ? i18n.t('book_list.badge_new_title', { days })
      : i18n.t('book_list.badge_added_title', { count: recentAddedCount, days });
    recentBadgeHtml = `<span class="book-card-recent-badge${isNewSeries ? ' is-new' : ''}" data-role="card-recent-badge" title="${tip}">${label}</span>`;
  }

  const isSelectableCard = options.allowSelection && !item.is_author_group;
  if (isSelectableCard) card.classList.add('book-card--selectable');
  const selectionToggleHtml = isSelectableCard
    ? `<button type="button" class="book-card-select-toggle" data-role="book-card-select-toggle" aria-pressed="false" aria-label="${i18n.t('book_list.select_work')}" title="${i18n.t('book_list.select_work')}"><i class="lc lc-check" aria-hidden="true"></i></button>`
    : '';
  const resumeButtonHtml = showResumeAction
    ? `<button class="btn-resume-series" title="${options.actionTitle || i18n.t('book_list.action_read')}"><i class="lc lc-book-open"></i></button>`
    : '';

  card.innerHTML = `
    <div class="book-card-cover">
      <div class="book-card-overlay"></div>
      <img src="${imgSrc}" ${imgDataSrcAttr} alt="${displayTitle}" decoding="async" loading="lazy"${fetchPriorityAttr}${coverObjectPositionStyle}>
      ${selectionToggleHtml}
      ${badgeHtml}
      ${favBtnHtml}
      ${lockedBadgeHtml}
      ${recentBadgeHtml}
      ${infoBtnHtml}
      ${audiobookCompletedDotHtml}
      ${resumeButtonHtml}
      ${progressBarHtml}
    </div>
    <div class="book-card-info">
      <h4 class="book-card-title" title="${displayTitle}">${displayTitle}</h4>
      ${subTextHtml}
    </div>
  `;

  const imgEl = card.querySelector('img');
  if (imgEl && !shouldHideCover) {
    imgEl.onerror = () => {
      const currentSrc = imgEl.getAttribute('src') || '';
      if (currentSrc !== fallbackCoverSrc && !currentSrc.startsWith('data:image/svg+xml')) {
        imgEl.setAttribute('src', fallbackCoverSrc);
        return;
      }
      imgEl.onerror = null;
      const svgUri = buildTextCoverDataUri({ title: item.title, format: coverFormat, seed: item.id });
      imgEl.setAttribute('src', svgUri);
    };
  }

  if (imgEl && useLazyLoad && !shouldHideCover) {
    if (imgEl.dataset && imgEl.dataset.src) {
      if (lazyImageObserver) {
        lazyImageObserver.observe(imgEl);
      } else {
        // IntersectionObserver 미지원 환경: 관찰 없이 바로 실제 src로 교체
        // (src를 먼저 바꾼 뒤 wireCoverFadeIn을 걸어야 하는 이유는 위 lazyImageObserver
        // 콜백의 주석 참고 - 순서가 바뀌면 플레이스홀더 기준으로 즉시 is-loaded가 붙는다)
        imgEl.src = imgEl.dataset.src;
        wireCoverFadeIn(imgEl);
      }
    }
  } else if (imgEl) {
    // lazy-load를 안 쓰거나(useLazyLoad=false) 커버를 숨긴 경우: imgSrc가 처음부터 최종 src이므로
    // 여기서 바로 fade-in을 건다(이후 dataset.src로의 별도 교체가 없음).
    wireCoverFadeIn(imgEl);
  }

  syncBookSelectionCard(card);



  // 재생 버튼 클릭 핸들러 명시적 바인딩 (실제 리스너는 initCardEventDelegation에서 위임 등록)
  const resumeBtn = card.querySelector('.btn-resume-series');
  if (resumeBtn && typeof options.onActionClick === 'function') {
    resumeBtn._onClick = (e) => {
      e.stopPropagation();
      e.preventDefault();
      options.onActionClick(e, item);
    };
  }

  const favBtn = card.querySelector('[data-role="card-favorite-toggle"]');
  if (favBtn) {
    favBtn._onClick = (e) => {
      e.stopPropagation();
      e.preventDefault();
      // 저장된 data-next-status가 아니라 지금 별 상태에서 계산한다(성공 후 속성이 낡아 해제가 안 되던 문제).
      const nextStatus = readNextFavoriteStatus(favBtn);
      const bookIdRaw = favBtn.getAttribute('data-book-id') || '';
      const parsedBookId = Number.parseInt(bookIdRaw, 10);
      const bookId = Number.isFinite(parsedBookId) ? parsedBookId : null;
      toggleCardFavoriteEvent(e, favBtn.getAttribute('data-favorite-name') || '', bookId, nextStatus, item.is_author_group ? (item.author_key || '') : null, item.library_id ?? null);
    };
  }

  // 우클릭 컨텍스트 메뉴 바인딩 (이 책 스캔용) — 작가별 모음 카드는 여러 시리즈의 집계라
  // "이 책 스캔"/"읽지않음으로 변경" 등 단일 책·시리즈 전제 액션이 성립하지 않으므로, 대신
  // 실제로 성립하는 액션(컬렉션 일괄 추가)만 담은 전용 축소 메뉴(author_group_context_menu.js)를 띄운다.
  card._onContextMenu = (e) => {
    e.preventDefault();
    e.stopPropagation();

    if (item.is_author_group) {
      if (typeof window.showAuthorGroupContextMenu === 'function') {
        window.showAuthorGroupContextMenu(e.clientX, e.clientY, item);
      }
      return;
    }

    // book_id가 존재하는 경우에만 실행 (시리즈 카드인 경우 대리 book_id 설정 가능)
    const targetBookId = item.id || item.representative_book_id || null;
    if (typeof window.showBookContextMenu === 'function') {
      window.showBookContextMenu(e.clientX, e.clientY, targetBookId, displayTitle, false, {
        markUnreadScope: options.markUnreadScope || 'book',
        seriesName: item.series_name || '',
        libraryId: item.library_id ?? null,
        fileFormat: fmt,
        hasProgress: readingIsComplete || pagesRead > 0,
        isCompleted: readingIsComplete,
      });
    }
  };

  // 모바일 터치 대응 (롱 프레스 감지) — 작가별 모음 카드는 전용 축소 메뉴로 분기
  card._onTouchStart = (e) => {
    if (item.is_author_group) {
      if (typeof window.handleLongPressTouchStart === 'function') {
        window.handleLongPressTouchStart(e, (x, y) => {
          if (typeof window.showAuthorGroupContextMenu === 'function') {
            window.showAuthorGroupContextMenu(x, y, item);
          }
        });
      }
      return;
    }
    const targetBookId = item.id || item.representative_book_id || null;
    if (typeof window.handleLongPressTouchStart === 'function') {
      window.handleLongPressTouchStart(e, (x, y) => {
        if (typeof window.showBookContextMenu === 'function') {
          window.showBookContextMenu(x, y, targetBookId, displayTitle, false, {
            markUnreadScope: options.markUnreadScope || 'book',
            seriesName: item.series_name || '',
            libraryId: item.library_id ?? null,
            fileFormat: fmt,
            hasProgress: readingIsComplete || pagesRead > 0,
            isCompleted: readingIsComplete,
          });
        }
      });
    }
  };

  card._onTouchMove = (e) => {
    if (typeof window.handleLongPressTouchMove === 'function') {
      window.handleLongPressTouchMove(e);
    }
  };

  card._onTouchEnd = (e) => {
    if (typeof window.handleLongPressTouchEnd === 'function') {
      window.handleLongPressTouchEnd(e);
    }
  };

  card._onTouchCancel = card._onTouchEnd;

  return card;
}

// 최근 읽은 도서 그리드 렌더링
export function renderHistoryGrid(booksList) {
  const container = document.getElementById('books-list-container');
  if (!container) return;

  clearBookSelection();
  resetGridPruning();
  if (booksList.length === 0) {
    const tNoHistory = window.i18n ? window.i18n.t('common.no_history_books') : '최근에 읽은 도서 내역이 없습니다.';
    container.innerHTML = `<div class="loading-spinner">${tNoHistory}</div>`;
    return;
  }

  container.innerHTML = '';
  const fragment = document.createDocumentFragment();
  booksList.forEach(item => {
    const isSeriesHistory = (parseInt(item.book_count, 10) || 0) > 1;
    const normalizedTitle = stripLeadingBracketTags(normalizeBookTitle(item));
    const card = createBookCard(item, isSeriesHistory ? {
      showVolumeCount: true,
      markUnreadScope: 'series',
      actionTitle: i18n.t('collections.action_resume'),
      onPrimaryClick: (e) => openBookDetail(e, item.series_name || normalizedTitle, item.library_id, item.representative_book_id, item.series_alias || item.series_name || normalizedTitle),
      onActionClick: (e) => {
        if (typeof window.resumeSeries === 'function') {
          window.resumeSeries(e, item.series_name, item.library_id, item.representative_book_id);
        }
      }
    } : {
      showProgress: true,
      markUnreadScope: 'series',
      actionTitle: i18n.t('collections.action_resume'),
      onPrimaryClick: (e) => openBookDetail(e, item.series_name || normalizedTitle, item.library_id, item.id),
      onActionClick: (e) => {
        if (state.currentLibraryType === 'video') {
          openBookDetail(e, item.series_name || normalizedTitle, item.library_id, item.id);
          return;
        }
        openReader(item.id, item.file_format, normalizedTitle, item.pages_read, item.total_pages);
      }
    });
    fragment.appendChild(card);
  });
  container.appendChild(fragment);
}

// 도서 시리즈 카드 하나 생성 (append/prepend/정리된 카드 복원에서 공용으로 사용)
// priority: 최초 렌더링 시 화면에 바로 보이는 앞쪽 카드에 "high" 힌트를 주기 위한 옵션
// (renderBooksGrid -> appendBooksGrid의 highPriorityCount 참고). 무한 스크롤로 뒤에 붙는
// 카드나 정리(pruning) 후 복원되는 카드는 이미 화면 안/밖 여부가 다르므로 해당 없음(undefined).
export function buildSeriesGridCard(item, priority) {
  const detailDisplayTitle = resolveCardDisplayTitle(item, true);
  const currentLibraryId = String(state.currentLibraryId ?? '');
  const isSpecialCategory = ['home', 'history', 'plugins', 'settings'].includes(currentLibraryId)
    || currentLibraryId.startsWith('plugin_');
  return createBookCard(item, {
    showVolumeCount: true,
    allowSelection: !isSpecialCategory && (state.currentLibraryType === 'general' || state.currentLibraryType === 'adult'),
    markUnreadScope: 'series',
    actionTitle: i18n.t('collections.action_resume'),
    imagePriority: priority,
    onPrimaryClick: item.is_author_group
      ? (e) => window.onAuthorGroupCardClick?.(item)
      : (e) => openBookDetail(e, item.series_name, item.library_id, item.representative_book_id, detailDisplayTitle),
    onActionClick: (e) => {
      if (item.is_author_group) return;
      if (typeof window.resumeSeries === 'function') {
        window.resumeSeries(e, item.series_name, item.library_id, item.representative_book_id);
      }
    }
  });
}
initGridPruning(buildSeriesGridCard);

// 최초 렌더링 시 fetchpriority="high"를 줄 앞쪽 카드 수 (대략 2행 분량 - 실제 컬럼 수와 무관하게
// 넉넉히 잡아도, 화면 밖 카드는 어차피 lazy-load가 늦게 실제 요청을 보내므로 부작용이 없다)
const INITIAL_HIGH_PRIORITY_IMAGE_COUNT = 12;

// 도서 시리즈 목록 렌더링
export function renderBooksGrid(seriesList) {
  const container = document.getElementById('books-list-container');
  if (!container) return;

  resetGridPruning();
  clearBookSelection();
  if (seriesList.length === 0) {
    const t = (key, fallback) => (window.i18n ? window.i18n.t(key, fallback) : fallback);
    // 작가별 모드에선 작가 정보가 없는 책(TXT 등)이 하나도 안 보일 수 있다 - "도서가 없다"고 하면 책이 사라진 걸로 오해하므로
    // 모드 때문이라는 걸 알리고 기본 보기로 바로 돌아갈 버튼을 둔다
    if (effectiveGroupMode(state.currentLibraryType, state.groupMode) === 'author') {
      container.innerHTML = `<div class="loading-spinner library-empty-state">
          <p>${t('common.no_author_group_books', '작가별 보기에 표시할 도서가 없습니다.')}</p>
          <p class="library-empty-state__hint">${t('common.no_author_group_hint', '작가 정보가 있는 도서만 작가별로 모입니다.')}</p>
          <button type="button" class="ridi-link-btn" data-role="empty-switch-default-view"><i class="lc lc-layout-grid"></i> ${t('common.switch_to_default_view', '기본 보기로 전환')}</button>
        </div>`;
      container.querySelector('[data-role="empty-switch-default-view"]')?.addEventListener('click', () => window.switchGroupMode?.('default'));
      return;
    }
    const tNoBooks = t('common.no_library_books', '보관함에 등록된 도서가 없습니다.');
    container.innerHTML = `<div class="loading-spinner">${tNoBooks}</div>`;
    return;
  }

  container.innerHTML = '';
  appendBooksGrid(seriesList, INITIAL_HIGH_PRIORITY_IMAGE_COUNT);
}

// 도서 시리즈 목록 추가 (무한 스크롤 연동)
export function appendBooksGrid(seriesList, highPriorityCount = 0) {
  const container = document.getElementById('books-list-container');
  if (!container) return;

  const fragment = document.createDocumentFragment();
  seriesList.forEach((item, index) => {
    fragment.appendChild(buildSeriesGridCard(item, index < highPriorityCount ? 'high' : undefined));
  });
  container.appendChild(fragment);
  notifyCardsAppended(seriesList);
}

// 도서 시리즈 목록 앞쪽에 삽입 (초성 점프 이후 위쪽 무한 스크롤 연동)
export function prependBooksGrid(seriesList) {
  const container = document.getElementById('books-list-container');
  if (!container) return;

  const fragment = document.createDocumentFragment();
  seriesList.forEach(item => fragment.appendChild(buildSeriesGridCard(item)));
  container.insertBefore(fragment, container.firstChild);
  notifyCardsPrepended(seriesList);
}

// 대시보드 최근 읽은 도서 렌더링
export function renderDashboardHistory(booksList) {
  const container = document.getElementById('dashboard-history-row');
  if (!container) return;

  clearBookSelection();
  if (booksList.length === 0) {
    const tNoHistory = window.i18n ? window.i18n.t('common.no_history_books') : '최근에 읽은 도서 내역이 없습니다.';
    container.innerHTML = `<div class="loading-spinner loading-spinner--compact">${tNoHistory}</div>`;
    return;
  }

  container.innerHTML = '';
  const fragment = document.createDocumentFragment();
  booksList.forEach(item => {
    const isSeriesHistory = (parseInt(item.book_count, 10) || 0) > 1;
    const normalizedTitle = stripLeadingBracketTags(normalizeBookTitle(item));
    const targetSeriesName = item.series_name || item.title || normalizedTitle;
    const targetLibraryId = item.library_id || null;
    const targetBookId = item.book_id || item.id || item.representative_book_id;
    const fileFormat = (item.file_format || '').toLowerCase();
    const isAudio = fileFormat === 'audiobook' || fileFormat === 'audio';

    const card = createBookCard(item, {
      showProgress: true,
      hideTitle: true,
      markUnreadScope: 'series',
      lazyLoad: false,
      actionTitle: i18n.t('collections.action_resume'),
      onPrimaryClick: (e) => {
        console.log('[Dashboard-ReadingHistory] Card Primary Clicked (Opening Detail):', { targetSeriesName, targetLibraryId, targetBookId });
        if (typeof window.openBookDetail === 'function') {
          window.openBookDetail(e, targetSeriesName, targetLibraryId, targetBookId, item.series_alias || targetSeriesName);
        }
      },
      onActionClick: (e) => {
        console.log('[Dashboard-ReadingHistory] Card Action Clicked (Opening Reader):', { targetBookId, targetSeriesName, fileFormat });
        if (state.currentLibraryType === 'video' && typeof window.openBookDetail === 'function') {
          window.openBookDetail(e, targetSeriesName, targetLibraryId, targetBookId, item.series_alias || targetSeriesName);
        } else if (isAudio && typeof window.openAudioPlayer === 'function') {
          window.openAudioPlayer(targetBookId);
        } else if (targetBookId && fileFormat && typeof window.openReader === 'function') {
          window.openReader(targetBookId, fileFormat, normalizedTitle, item.pages_read || 0, item.total_pages || 0);
        } else if (typeof window.resumeSeries === 'function') {
          window.resumeSeries(e, targetSeriesName, targetLibraryId, targetBookId);
        }
      }
    });
    fragment.appendChild(card);
  });
  container.appendChild(fragment);
}

// 대시보드 신규 추가 도서 렌더링
export function renderDashboardRecentlyAdded(booksList) {
  const container = document.getElementById('dashboard-new-row');
  if (!container) return;

  if (booksList.length === 0) {
    container.innerHTML = `<div class="loading-spinner loading-spinner--compact">${i18n.t('book_list.no_recent_added')}</div>`;
    return;
  }

  container.innerHTML = '';
  const fragment = document.createDocumentFragment();
  booksList.forEach(item => {
    const normalizedTitle = stripLeadingBracketTags(normalizeBookTitle(item));
    const card = createBookCard(item, {
      isNew: true,
      hideTitle: true,
      lazyLoad: false,
      actionTitle: i18n.t('collections.action_read'),
      onPrimaryClick: (e) => openBookDetail(e, item.series_name || normalizedTitle, item.library_id, item.id),
      onActionClick: (e) => {
        if (state.currentLibraryType === 'video') {
          openBookDetail(e, item.series_name || normalizedTitle, item.library_id, item.id);
          return;
        }
        openReader(item.id, item.file_format, normalizedTitle, 0, item.total_pages);
      }
    });
    fragment.appendChild(card);
  });
  container.appendChild(fragment);
}

window.toggleCardFavoriteEvent = async (event, name, bookId, nextStatus, authorKey = null, libraryId = null) => {
  if (event) {
    event.stopPropagation();
    event.preventDefault();
  }

  console.log(`[Favorite-Action] 카드 즐겨찾기 별 클릭: name="${name}", bookId=${bookId}, nextStatus=${nextStatus}, authorKey=${authorKey}, currentLibId=${state.currentLibraryId}`);

  // 즉시 UI 피드백 반영 (Optimistic Update)
  // 주의: 이 핸들러는 document에 위임 등록된 클릭 리스너(initCardEventDelegation) 안에서
  // favBtn._onClick(e)로 "수동 호출"되므로, 이벤트 디스패치상의 event.currentTarget은
  // 실제 리스너가 붙은 document를 계속 가리킨다(document는 truthy라 예전엔 fallback으로
  // 못 내려가 btn=document가 되고 document.classList가 undefined라 에러가 났었음).
  // 따라서 실제 버튼 엘리먼트는 항상 target.closest로 찾아야 한다.
  const btn = event && event.target && event.target.closest ? event.target.closest('.btn-card-fav-toggle') : null;
  // 요청이 끝나기 전 재클릭은 무시한다(엇갈린 요청 방지).
  if (btn && isFavoritePending(btn)) return;
  const requestedStatus = Number(nextStatus) === 1 ? 1 : 0;
  let snapshot = null;
  if (btn) {
    snapshot = snapshotFavoriteState(btn);
    setFavoritePending(btn, true);
    applyFavoriteState(btn, requestedStatus === 1);
  }

  let res;
  try {
    if (authorKey) {
      console.log(`[Favorite-Action] window.toggleAuthorFavoriteAction 호출 (authorKey="${authorKey}", status=${requestedStatus})`);
      res = await window.toggleAuthorFavoriteAction(authorKey, requestedStatus);
    } else if (bookId && state.currentLibraryId === 'history') {
      console.log(`[Favorite-Action] window.toggleFavoriteAction 호출 (bookId=${bookId}, status=${requestedStatus})`);
      res = await window.toggleFavoriteAction(bookId, requestedStatus);
    } else {
      console.log(`[Favorite-Action] window.toggleSeriesFavoriteAction 호출 (name="${name}", libraryId=${libraryId}, status=${requestedStatus})`);
      res = await window.toggleSeriesFavoriteAction(name, requestedStatus, libraryId);
    }
  } catch (error) {
    // 네트워크 오류나 JSON이 아닌 응답이면 API 래퍼가 예외를 던진다 - 실패로 처리해 화면을 되돌린다.
    console.error('[Favorite-Action] 즐겨찾기 요청 실패:', error);
    res = { success: false };
  }
  if (btn) setFavoritePending(btn, false);
  console.log(`[Favorite-Action] 토글 API 응답 결과:`, res);

  if (res && res.success) {
    showToast(i18n.t(requestedStatus === 1 ? 'book_list.fav_added' : 'book_list.fav_removed', { name }), 'success');

    if (state.currentLibraryId === 'home') {
      if (typeof window.loadDashboardData === 'function') window.loadDashboardData();
    } else if (state.currentLibraryId === 'history') {
      if (typeof window.loadReadingHistory === 'function') window.loadReadingHistory();
    } else {
      if (typeof window.loadBooksList === 'function') window.loadBooksList(false);
    }
  } else {
    // 실패 시 UI 복원
    if (btn && snapshot) restoreFavoriteState(btn, snapshot);
    showToast(i18n.t('book_list.fav_update_failed'), 'error');
  }
};
