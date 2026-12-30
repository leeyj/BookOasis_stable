import { state } from './state.js';
import { getSortOption, normalizeSortValue, toggleLibrarySortMenu } from './library_sort_menu.js';
import * as api from './api.js';
import { renderHistoryGrid, renderBooksGrid, appendBooksGrid, prependBooksGrid } from './ui.js';
import { openReader } from './reader_loader.js';
import { initInfiniteScrollObserver } from './infinite_scroll.js';
import { stripLeadingBracketTags } from './series_display.js';
import { mountIndexScrollbar, unmountIndexScrollbar } from './index_scrollbar.js';
import { BookListRefreshState, getLoadedPageRange } from './book_list_refresh_state.js';
import { resolveSearchNavigation } from './search_navigation.js';
import { lazyModule } from './utils/lazy_module.js';
import { syncTableModeUi } from './table_view/mode.js';
import { isVideoCourseGrid, effectiveGroupMode } from './video_grid_mode.js';

const loadTableView = lazyModule(() => import('./table_view/index.js'));

let filterDebounceTimer = null;
let totalsRequestSerial = 0;
const bookListRefreshState = new BookListRefreshState();
let refreshAfterCurrentLoad = false;

function isBookListViewActive() {
  const currentId = String(state.currentLibraryId || '');
  return !(
    ['home', 'history', 'collection', 'smart_rec', 'tts_ready', 'settings', 'plugins'].includes(currentId)
    || currentId.startsWith('plugin_')
  );
}

function getBookListKey(type = state.currentLibraryType, libraryId = state.currentLibraryId) {
  return `${String(type || 'general')}:${String(libraryId ?? '')}`;
}

function isDetailViewVisible() {
  const detailView = document.getElementById('book-detail-view');
  return !!detailView && detailView.style.display !== 'none';
}

// 목록을 불러오는 도중 들어온 갱신 요청은 버리지 않고, 로딩이 끝난 직후 한 번 다시 확인한다.
function flushQueuedBookListRefresh() {
  if (!refreshAfterCurrentLoad) return;
  refreshAfterCurrentLoad = false;
  setTimeout(() => refreshBooksListIfStale(), 0);
}

function captureBookListScrollPosition() {
  const mainContent = document.querySelector('.library-main-content');
  const mainTop = Number(mainContent?.scrollTop || 0);
  const documentTop = Number(window.pageYOffset || document.documentElement.scrollTop || document.body.scrollTop || 0);
  return {
    scrollTop: mainTop > 0 ? mainTop : documentTop,
    scrollUseDocument: !mainContent || (mainTop === 0 && documentTop > 0),
  };
}

function restoreBookListScrollPosition(position, type, libraryId) {
  const restore = () => {
    if (state.currentLibraryType !== type || String(state.currentLibraryId || '') !== libraryId) return;
    const top = Math.max(0, Number(position.scrollTop) || 0);
    const mainContent = document.querySelector('.library-main-content');
    if (position.scrollUseDocument) {
      window.scrollTo(0, top);
      document.documentElement.scrollTop = top;
      document.body.scrollTop = top;
    } else if (mainContent) {
      mainContent.scrollTop = top;
    }
  };
  requestAnimationFrame(restore);
  setTimeout(restore, 80);
}

// 스캔 전에 화면에 로드돼 있던 페이지 범위(firstPage..lastPage)를 다시 불러오고 스크롤을 복원한다.
async function loadBookListToPosition(type, libraryId, firstPage, lastPage, position) {
  await loadBooksList(false, firstPage, { keepCurrentGrid: true });
  while (
    state.currentLibraryType === type
    && String(state.currentLibraryId || '') === libraryId
    && state.hasMore
    && state.currentPage <= lastPage
  ) {
    const nextPage = state.currentPage;
    await loadBooksList(true);
    if (state.currentPage === nextPage && state.hasMore) break;
  }
  restoreBookListScrollPosition(position, type, libraryId);
}

// 스캔 종료 시 호출한다. 이미 목록 요청이 진행 중이면 그 요청이 끝난 뒤 최신 목록으로 다시
// 불러오도록 예약해서(버리지 않고) 스캔 완료 알림이 유실되지 않게 한다.
export function invalidateBookListAfterScan() {
  bookListRefreshState.invalidate(getBookListKey());
  return refreshBooksListIfStale();
}

// 상세 화면이 열려 있는 동안에는 그 밑의 그리드가 그대로 남아 있으므로 네트워크 요청을 미루고,
// 목록으로 돌아올 때 그사이 무효화된 목록만 다시 불러온다.
export function refreshBooksListIfStale() {
  const listKey = getBookListKey();
  if (!bookListRefreshState.isStale(listKey) || !isBookListViewActive() || isDetailViewVisible()) return false;

  if (state.isLoading || state.isLoadingPrevious) {
    refreshAfterCurrentLoad = true;
    return false;
  }

  refreshAfterCurrentLoad = false;
  const { firstPage, lastPage } = getLoadedPageRange(
    state.firstLoadedPage,
    state.currentPage,
    state.hasMore,
  );
  loadBookListToPosition(
    state.currentLibraryType,
    String(state.currentLibraryId || ''),
    firstPage,
    lastPage,
    captureBookListScrollPosition(),
  ).catch((error) => console.warn('[Book-List] 스캔 후 목록 갱신 실패:', error));
  return true;
}

export function normalizeMetadataToken(token) {
  if (!token) return '';
  return String(token)
    .replace(/^[\s'"\[\],]+|[\s'"\[\],]+$/g, '')
    .replace(/\s{2,}/g, ' ')
    .trim();
}


export function updateLibraryTotalCount(items, totals = null) {
  const countSpan = document.getElementById('library-total-count');
  if (!countSpan) return;
  const serverSeriesCount = Number(totals?.total_series_count);
  const serverBookCount = Number(totals?.total_book_count);
  const hasServerTotals = Number.isFinite(serverSeriesCount) && Number.isFinite(serverBookCount);
  const seriesCount = hasServerTotals ? serverSeriesCount : items.length;
  const bookCount = hasServerTotals
    ? serverBookCount
    : items.reduce((sum, item) => sum + (parseInt(item.book_count) || 1), 0);

  // 미디어 타입별로 "권" 단위가 어울리지 않는 경우(오디오북=트랙, 영상=편)를 위한 라벨 분기.
  const i18nKey = state.currentLibraryType === 'audiobook'
    ? 'book_list.total_count_audiobook'
    : state.currentLibraryType === 'video'
      ? 'book_list.total_count_video'
      : 'book_list.total_count';

  countSpan.innerText = i18n.t(i18nKey, {seriesCount: seriesCount.toLocaleString(), bookCount: bookCount.toLocaleString()});
}

// 고정 필터(읽음 상태). 영상 강좌는 전용 그리드라 이 필터를 쓰지 않는다.
export function getActiveReadFilter() {
  return state.currentLibraryType === 'video' ? '' : (state.readFilter || '');
}

// 목록을 받는 중(책이 많으면 1~3초)에 들어온 검색어나 카테고리 이동을 버리면 화면과 결과가 어긋난다.
// 받는 중인 목록과 조건이 다르면 로딩이 끝날 때까지 기다렸다가 그때의 조건으로 다시 부른다.
let activeListRequest = null;
let listRetryTimer = null;
let listRetryCount = 0;

function listRequestSignature() {
  return JSON.stringify([
    getBookListKey(), state.searchQuery || '', state.filterGenres || [], state.filterTags || [],
    state.currentSortDirection || '', state.groupMode || '', state.authorKeyFilter || '', getActiveReadFilter(),
  ]);
}

function retryBooksListLater() {
  clearTimeout(listRetryTimer);
  if (activeListRequest === listRequestSignature()) return; // 같은 조건을 이미 받는 중이다
  if (++listRetryCount > 400) { // 약 60초
    listRetryCount = 0;
    console.warn('[Book-List] loadBooksList gave up: still loading');
    return;
  }
  listRetryTimer = setTimeout(() => {
    // 기다리는 사이 최근 읽은 도서·스마트 추천 같은 화면으로 옮겼으면 그 화면을 덮어쓰지 않는다.
    if (!isBookListViewActive()) {
      listRetryCount = 0;
      return;
    }
    loadBooksList(false);
  }, 150);
}

// 1. 도서 시리즈 목록 로드
export async function loadBooksList(isAppend = false, startPage = null, options = {}) {
  const currentId = state.currentLibraryId || '';
  if (['home', 'collection', 'settings', 'plugins'].includes(currentId) || currentId.startsWith('plugin_')) {
    console.warn(`[Book-List] loadBooksList skipped: currentLibraryId=${currentId} is not a book list category.`);
    return;
  }

  // 표 모드(관리자 전용 테이블 뷰): 같은 진입점으로 들어와 표를 다시 그린다 - 카테고리 이동·검색·필터가 그대로 반영된다.
  // 다음 쪽은 표가 스스로 불러오므로 그리드 무한 스크롤 요청(isAppend)은 받지 않는다.
  if (syncTableModeUi()) {
    if (isAppend) return;
    state.hasMore = false;
    state.hasPrevious = false;
    unmountIndexScrollbar();
    const tableListKey = getBookListKey();
    const tableRefreshVersion = bookListRefreshState.beginRequest(tableListKey);
    const loaded = await (await loadTableView()).reloadSeriesTable();
    if (loaded && tableListKey === getBookListKey()) {
      bookListRefreshState.markLoaded(tableListKey, tableRefreshVersion);
    }
    return;
  }

  // 영상 강좌 개별 카테고리: 스캔 후 갱신처럼 여기로 들어와도 공용 카드로 바꾸지 않고 전용 그리드를 다시 부른다.
  // 전용 그리드는 한 번에 전부 불러오므로 무한 스크롤 요청(isAppend)은 받지 않는다.
  if (isVideoCourseGrid(state.currentLibraryType, state.currentLibraryId)) {
    state.hasMore = false;
    state.hasPrevious = false;
    ['infinite-scroll-spinner', 'infinite-scroll-spinner-top'].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.style.display = 'none';
    });
    if (isAppend || typeof window.loadVideoCourseGrid !== 'function') return;
    const videoListKey = getBookListKey();
    const videoRefreshVersion = bookListRefreshState.beginRequest(videoListKey);
    const loaded = await window.loadVideoCourseGrid(Number(state.currentLibraryId), options);
    if (loaded) bookListRefreshState.markLoaded(videoListKey, videoRefreshVersion);
    return;
  }

  if (state.isLoading) {
    console.warn('[Book-List] loadBooksList skipped: already loading');
    if (!isAppend) retryBooksListLater();
    return;
  }

  const container = document.getElementById('books-list-container');
  if (!container) {
    console.warn('[Book-List] loadBooksList skipped: #books-list-container missing');
    return;
  }
  const spinner = document.getElementById('infinite-scroll-spinner');
  // 요청 시점의 목록/무효화 버전을 기억해 두었다가, 응답이 오래된 것이면 최신 무효화를 지우지 않게 한다.
  const requestType = state.currentLibraryType;
  const requestLibraryId = String(state.currentLibraryId || '');
  const requestListKey = getBookListKey(requestType, requestLibraryId);
  const requestRefreshVersion = bookListRefreshState.beginRequest(requestListKey);
  container.classList.toggle('author-drilldown-active', !!state.authorKeyFilter);

  state.isLoading = true;
  activeListRequest = listRequestSignature();
  if (!isAppend) {
    clearTimeout(listRetryTimer);
    listRetryCount = 0;
  }
  console.log(`[Book-List] loadBooksList 시작 - type=${state.currentLibraryType}, libraryId=${state.currentLibraryId}, isAppend=${isAppend}`);
  
  try {
    const limit = state.LIMIT || 60;
    const targetPage = isAppend ? state.currentPage : (startPage || 1);
    const requestFilters = {
      type: state.currentLibraryType,
      libraryId: state.currentLibraryId,
      search: state.searchQuery || '',
      genres: (state.filterGenres || []).map(normalizeMetadataToken).filter(Boolean),
      tags: (state.filterTags || []).map(normalizeMetadataToken).filter(Boolean),
      readFilter: getActiveReadFilter(),
    };
    const totalsSerial = isAppend ? totalsRequestSerial : ++totalsRequestSerial;

    if (!isAppend) {
      state.currentPage = targetPage;
      state.hasMore = true;
      state.firstLoadedPage = targetPage;
      state.hasPrevious = targetPage > 1;
      // 스캔 후 자동 갱신(keepCurrentGrid)은 기존 그리드를 유지한 채 교체해 깜빡임을 줄인다.
      if (!options.keepCurrentGrid) {
        container.innerHTML = `<div class="loading-spinner"><i class="lc lc-loader-circle lc-spin"></i> ${i18n.t('book_list.loading')}</div>`;
        const countSpan = document.getElementById('library-total-count');
        if (countSpan) countSpan.innerText = '';
      }
    }

    const data = await api.fetchBooksList({
      type: requestFilters.type,
      libraryId: requestFilters.libraryId,
      page: targetPage,
      limit,
      search: requestFilters.search,
      sort: state.currentSortDirection || 'asc',
      genres: requestFilters.genres,
      tags: requestFilters.tags,
      groupBy: effectiveGroupMode(state.currentLibraryType, state.groupMode) === 'author' ? 'author' : '',
      authorKey: state.authorKeyFilter || '',
      readFilter: requestFilters.readFilter,
    });

    // 받는 사이 최근 읽은 도서·스마트 추천 같은 화면으로 옮겼으면 늦게 온 목록으로 덮어쓰지 않는다.
    if (!isBookListViewActive()) return;

    if (!data.success) {
      container.innerHTML = `<div class="loading-spinner">${i18n.t('book_list.load_fail', {error: data.error || ''})}</div>`;
      return;
    }

    const incomingSeries = Array.isArray(data.series) ? data.series : [];

    if (isAppend) {
      state.currentBooksData = state.currentBooksData.concat(incomingSeries);
      appendBooksGrid(incomingSeries);
    } else {
      state.currentBooksData = incomingSeries;
      renderBooksGrid(state.currentBooksData);
    }

    const isSameList = state.currentLibraryType === requestType
      && String(state.currentLibraryId || '') === requestLibraryId;
    if (!isAppend && isSameList) {
      bookListRefreshState.markLoaded(requestListKey, requestRefreshVersion);
    }

    state.filteredBooksData = state.currentBooksData;
    if (!isAppend) {
      api.fetchBooksTotals(requestFilters)
        .then((totals) => {
          const isSameList = state.currentLibraryType === requestFilters.type
            && String(state.currentLibraryId || '') === String(requestFilters.libraryId || '');
          if (totalsSerial === totalsRequestSerial && isSameList && totals.success) {
            updateLibraryTotalCount([], totals);
          }
        })
        .catch((error) => console.warn('[Book-List] 전체 수량 조회 실패:', error));
    }

    state.hasMore = !!data.has_more;
    state.currentPage = state.hasMore ? (targetPage + 1) : targetPage;

  if (spinner) {
    spinner.style.display = state.hasMore ? 'block' : 'none';
  }
  if (!isAppend) {
    const spinnerTop = document.getElementById('infinite-scroll-spinner-top');
    if (spinnerTop) spinnerTop.style.display = state.hasPrevious ? 'block' : 'none';
  }

  const gridView = document.getElementById('books-grid-view');
  const isGridActive = !!(gridView && gridView.style.display !== 'none');
  const sortDir = state.currentSortDirection || 'asc';
  // 가나다 오름/내림차순일 때는 아직 전체 목록을 다 불러오지 못한 상태(hasMore=true)여도
  // 초성 바로가기 바를 표시한다. handleIndexClick이 필요 시 추가 페이지를 더 불러온다.
  if (isGridActive && (sortDir === 'asc' || sortDir === 'desc')) {
    mountIndexScrollbar();
  } else {
    unmountIndexScrollbar();
  }
  } finally {
    state.isLoading = false;
    activeListRequest = null;
    flushQueuedBookListRefresh();
  }

  // 렌더링 및 스피너 상태 결정 완료 후 무한 스크롤 옵저버 재바인딩
  initInfiniteScrollObserver();
}

// 초성 바로가기 등으로 중간 페이지부터 로드된 경우, 위로 스크롤 시 이전 페이지를 앞에 이어붙인다.
export async function loadPreviousBooksPage() {
  if (state.isLoading || state.isLoadingPrevious || !state.hasPrevious) return;

  const container = document.getElementById('books-list-container');
  const mainContent = document.querySelector('.library-main-content');
  if (!container || !mainContent) return;

  const targetPage = state.firstLoadedPage - 1;
  if (targetPage < 1) {
    state.hasPrevious = false;
    return;
  }

  state.isLoadingPrevious = true;
  const spinnerTop = document.getElementById('infinite-scroll-spinner-top');
  if (spinnerTop) spinnerTop.classList.add('is-loading');

  try {
    const limit = state.LIMIT || 60;
    const data = await api.fetchBooksList({
      type: state.currentLibraryType,
      libraryId: state.currentLibraryId,
      page: targetPage,
      limit,
      search: state.searchQuery || '',
      sort: state.currentSortDirection || 'asc',
      genres: (state.filterGenres || []).map(normalizeMetadataToken).filter(Boolean),
      tags: (state.filterTags || []).map(normalizeMetadataToken).filter(Boolean),
      groupBy: effectiveGroupMode(state.currentLibraryType, state.groupMode) === 'author' ? 'author' : '',
      authorKey: state.authorKeyFilter || '',
      readFilter: getActiveReadFilter(),
    });

    if (!data.success) return;

    const incomingSeries = Array.isArray(data.series) ? data.series : [];
    if (incomingSeries.length === 0) {
      state.hasPrevious = false;
      return;
    }

    // 콘텐츠를 그리드 위쪽에 끼워넣으면 스크롤 위치가 밀려 보이므로,
    // 삽입 전후 높이 차이만큼 scrollTop을 보정해 사용자 시점을 그대로 유지한다.
    const heightBefore = container.scrollHeight;
    state.currentBooksData = incomingSeries.concat(state.currentBooksData);
    prependBooksGrid(incomingSeries);
    const heightAfter = container.scrollHeight;
    mainContent.scrollTop += (heightAfter - heightBefore);

    state.filteredBooksData = state.currentBooksData;
    state.firstLoadedPage = targetPage;
    state.hasPrevious = targetPage > 1;

    if (spinnerTop) spinnerTop.style.display = state.hasPrevious ? 'block' : 'none';
  } catch (e) {
    console.error('[Book-List] 이전 페이지 로드 실패:', e);
  } finally {
    state.isLoadingPrevious = false;
    if (spinnerTop) spinnerTop.classList.remove('is-loading');
    flushQueuedBookListRefresh();
  }
}

// 최근 읽은 도서 히스토리 목록 로드
export async function loadReadingHistory() {
  state.isLoading = true;
  state.hasMore = false;
  state.hasPrevious = false;
  const spinner = document.getElementById('infinite-scroll-spinner');
  if (spinner) spinner.style.display = 'none';
  const spinnerTop = document.getElementById('infinite-scroll-spinner-top');
  if (spinnerTop) spinnerTop.style.display = 'none';
  const container = document.getElementById('books-list-container');
  if (!container) { state.isLoading = false; return; }
  container.innerHTML = `<div class="loading-spinner"><i class="lc lc-loader-circle lc-spin"></i> ${i18n.t('book_list.history_loading')}</div>`;
  try {
    const data = await api.fetchReadingHistory(state.currentLibraryType);
    if (data.success) {
      let books = data.books || [];
      if (state.hideCompletedInHistory) {
        books = books.filter(b => {
          const fmt = String(b.file_format || '').toLowerCase();
          const isAudiobook = fmt === 'audiobook' || fmt === 'audio';
          const isCompleted = isAudiobook
            ? (b.is_completed === 1)
            : (b.is_completed === 1 || (b.total_pages > 0 && b.pages_read >= b.total_pages));
          const hasUnfinishedSiblings = Number(b.has_unfinished_siblings || 0) === 1;
          return !isCompleted || hasUnfinishedSiblings;
        });
      }
      renderHistoryGrid(books);
    } else {
      container.innerHTML = `<div class="loading-spinner">${i18n.t('book_list.history_fail', {error: data.error || ''})}</div>`;
    }
  } catch (e) {
    container.innerHTML = `<div class="loading-spinner">${i18n.t('book_list.server_error')}</div>`;
    console.error('히스토리 로드 오류:', e);
  } finally {
    state.isLoading = false;
  }
}

// 3. 도서 검색 필터링 (클라이언트 사이드 메모리 내 즉시 필터링)
export function filterBooks() {
  const searchInput = document.getElementById('library-search');
  const rawQuery = String(searchInput?.value || '').trim();
  const query = rawQuery.toLowerCase();
  state.searchQuery = query;
  updateSearchActionButtonUI(query);

  const activeHistoryState = window.history?.state;
  if (activeHistoryState?.view === 'search') {
    try {
      window.history.replaceState(
        { ...activeHistoryState, searchQuery: rawQuery },
        '',
        window.location.href
      );
    } catch (e) {}
  }

  // 영상 강좌 세션은 개별 라이브러리 보기에서만 별도의 클라이언트 필터러(video_library.js)를 쓴다.
  // "전체보기"(all)/즐겨찾기/히스토리는 tab_media_library.js::selectCategory()가 video여도
  // loadVideoCourseGrid가 아니라 이 공용 파이프라인(loadBooksList)으로 그리드를 채우므로,
  // 여기서도 똑같이 일반 파이프라인을 타야 한다 - 안 그러면 filterVideoCourses가 채워진 적
  // 없는 lastLoadedVideos(빈 배열)를 대상으로 필터링해서 검색 결과가 항상 0건으로 나온다.
  if (isVideoCourseGrid(state.currentLibraryType, state.currentLibraryId)) {
    if (typeof window.filterVideoCourses === 'function') window.filterVideoCourses();
    return;
  }

  // 홈/최근 읽은 도서에서 검색을 시작하면 전체보기로 이동하되, 이 검색 진입점은
  // history에 남겨 브라우저 뒤로가기/앞으로가기가 원래 화면과 검색 결과를 복원하게 한다.
  // 시리즈 상세가 열려 있을 때도 같은 방식으로 검색 결과 화면으로 이동한다(search_navigation.js 참고).
  const searchNavigation = resolveSearchNavigation({
    query,
    rawQuery,
    libraryId: state.currentLibraryId,
    detailVisible: isDetailViewVisible(),
  });
  if (searchNavigation && typeof window.selectCategory === 'function') {
    window.selectCategory(searchNavigation.categoryId, false, searchNavigation.options);
    return;
  }

  if (filterDebounceTimer) {
    clearTimeout(filterDebounceTimer);
  }
  filterDebounceTimer = setTimeout(() => {
    state.currentPage = 1;
    state.hasMore = true;
    loadBooksList(false);
  }, 220);
}

// 아이콘 전용 압축 버튼이라 라벨 텍스트를 innerText로 넣으면 34px 정사각 버튼 안에서
// 글자가 세로로 줄바꿈되며 깨져 보인다 - updateSortButtonUI와 동일하게 아이콘+sr-only로 표시한다.
export function updateSearchActionButtonUI(query) {
  const detailBtn = document.getElementById('btn-library-search-detail');
  if (detailBtn) detailBtn.style.display = query ? '' : 'none';
  const btn = document.getElementById('btn-library-search-action');
  if (!btn) return;
  if (query) {
    btn.innerHTML = `<i class="lc lc-x" aria-hidden="true"></i> <span class="sr-only">${i18n.t('common.reset')}</span>`;
    btn.title = i18n.t('common.reset');
  } else {
    btn.innerHTML = `<i class="lc lc-search" aria-hidden="true"></i> <span class="sr-only">${i18n.t('common.search')}</span>`;
    btn.title = i18n.t('common.search');
  }
}

export function clearLibrarySearchQuery() {
  if (filterDebounceTimer) {
    clearTimeout(filterDebounceTimer);
    filterDebounceTimer = null;
  }
  const searchInput = document.getElementById('library-search');
  if (searchInput) searchInput.value = '';
  state.searchQuery = '';
  updateSearchActionButtonUI('');
}

export function restoreLibrarySearchQuery(query = '') {
  const rawQuery = String(query || '').trim();
  const searchInput = document.getElementById('library-search');
  if (searchInput) searchInput.value = rawQuery;
  state.searchQuery = rawQuery.toLowerCase();
  updateSearchActionButtonUI(state.searchQuery);
}

export function updateSortButtonUI() {
  const btn = document.getElementById('btn-lib-sort');
  if (!btn) return;
  // 목록 제목 줄의 글자 버튼: 지금 정렬 이름이 보이고 ▾로 목록이 열린다는 걸 알린다
  // (예전엔 상단 헤더의 아이콘 전용 버튼이라 이름을 sr-only로 숨겼고 "지금 무슨 정렬인지 모른다"는 피드백이 있었다)
  const option = getSortOption(state.currentSortDirection || 'asc');
  const label = i18n.t(option.labelKey);
  btn.innerHTML = `<i class="${option.icon}"></i> <span>${label}</span> <i class="lc lc-chevron-down library-list-btn-caret"></i>`;
  btn.title = `${i18n.t('header.sort_title')}: ${label}`;
}

// 정렬 버튼: 정렬 기준 드롭다운을 연다 (기준이 8가지라 순환 버튼 대신 목록에서 고른다)
export function toggleLibrarySort() {
  const btn = document.getElementById('btn-lib-sort');
  if (!btn) return;
  toggleLibrarySortMenu(btn, {
    current: normalizeSortValue(state.currentSortDirection || 'asc'),
    onSelect: setLibrarySort,
  });
}

export function setLibrarySort(newSort) {
  state.currentSortDirection = normalizeSortValue(newSort);
  localStorage.setItem('library_sort_direction', state.currentSortDirection);

  updateSortButtonUI();

  state.currentPage = 1;
  state.hasMore = true;

  // 영상 강좌는 전용 그리드(loadVideoCourseGrid/renderVideoCourseCards)로 렌더링되는데,
  // 여기서 무조건 loadBooksList()를 타면 일반 도서용 공용 카드 렌더러(createBookCard)로
  // 전환되어 재생시간/분석전 배지가 오디오북 스타일(헤드폰 아이콘) 배지로 바뀌어 버린다.
  // filterBooks()와 동일하게, 특정 영상 라이브러리를 보는 중이면 영상 전용 정렬 경로로 위임한다.
  if (isVideoCourseGrid(state.currentLibraryType, state.currentLibraryId)) {
    if (typeof window.sortVideoCourses === 'function') window.sortVideoCourses();
    return;
  }

  loadBooksList(false);
}

// 시리즈 이어보기 로직
export async function resumeSeries(e, seriesName, libraryId, representativeBookId = null) {
  if (e) {
    e.stopPropagation();
    e.preventDefault();
  }
  console.log(`[Resume-Series] 시리즈 이어보기 요청: ${seriesName} (카테고리: ${libraryId})`);
  
  const activeLibId = libraryId || state.currentLibraryId || 'all';

  try {
    const data = await api.fetchMediaDetail(state.currentLibraryType, activeLibId, seriesName, representativeBookId);
    if (data.success && data.books && data.books.length > 0) {
      // 이어보기 우선순위 선정:
      // 1. 읽는 중인 도서 (0 < pages_read < total_pages 이며 미완료인 것)
      let targetBook = data.books.find(b => b.pages_read > 0 && b.pages_read < b.total_pages && !b.is_completed);
      
      // 2. 만약 없다면 아직 읽지 않은 첫 번째 도서
      if (!targetBook) {
        targetBook = data.books.find(b => !b.is_completed);
      }
      
      // 3. 만약 모든 책을 다 완독했거나 없다면 시리즈 내의 첫 번째 도서
      if (!targetBook) {
        targetBook = data.books[0];
      }

      // 오디오북은 상세 API가 트랙 목록을 반환하므로,
      // 트랙 ID와 작품 ID를 분리해서 플레이어를 직접 연다.
      if (state.currentLibraryType === 'audiobook' && typeof window.openAudioPlayer === 'function') {
        const resolvedAudiobookId = (data.meta && data.meta.id) ? data.meta.id : (targetBook.audiobook_id || representativeBookId || targetBook.id);
        const resumeTrackId = (data.meta && data.meta.current_track_id) ? data.meta.current_track_id : targetBook.id;
        const startTime = (data.meta && Number(data.meta.current_time) > 0)
          ? Number(data.meta.current_time)
          : (Number(targetBook.pages_read) || 0);
        window.openAudioPlayer(resolvedAudiobookId, resumeTrackId, startTime);
        return;
      }

      // 영상강좌는 도서용 openReader로 열 수 없으므로(txt/epub/pdf 리더는 강좌 id를 해석 못함),
      // 상세 화면에서 에피소드를 고르도록 유도한다.
      if (state.currentLibraryType === 'video' && typeof window.openBookDetail === 'function') {
        window.openBookDetail(e, seriesName, activeLibId, representativeBookId, seriesName);
        return;
      }

      console.log(`[Resume-Series] 이어보기 도서 선정 성공: ${targetBook.title} (ID: ${targetBook.id}, p.${targetBook.pages_read})`);
      openReader(targetBook.id, targetBook.file_format, targetBook.title, targetBook.pages_read, targetBook.total_pages);
    } else {
      alert(i18n.t('book_list.resume_fail_list'));
    }
  } catch (err) {
    console.error('[Resume-Series] 이어보기 로직 에러:', err);
    alert(i18n.t('book_list.resume_fail_error'));
  }
}

/**
 * 특정 데이터 인덱스(순서)가 렌더링되도록 페이지를 강제 확장하고 해당 엘리먼트로 스크롤합니다.
 * @param {number} targetIndex - state.filteredBooksData 기준의 인덱스
 */
export function jumpToIndex(targetIndex) {
  if (targetIndex < 0 || targetIndex >= state.filteredBooksData.length) return;

  const targetPage = Math.floor(targetIndex / state.LIMIT) + 1;

  // 만약 대상 인덱스가 현재 렌더링된 페이지 범위를 벗어난 경우 (스크롤을 안 내린 상태)
  // 해당 페이지까지 한 번에 렌더링하도록 갱신합니다.
  if (targetPage > state.currentPage - 1) {
    state.currentPage = targetPage + 1; // hasMore를 위해 +1
    const limit = targetPage * state.LIMIT;
    const pageItems = state.filteredBooksData.slice(0, limit);
    state.hasMore = limit < state.filteredBooksData.length;
    
    state.currentBooksData = pageItems;
    renderBooksGrid(pageItems);

    const spinner = document.getElementById('infinite-scroll-spinner');
    if (spinner) {
      spinner.style.display = state.hasMore ? 'block' : 'none';
    }
    
    // 무한 스크롤 옵저버 재바인딩
    initInfiniteScrollObserver();
  }

  // 렌더링이 완료된 후 약간의 지연을 주고 DOM을 찾아 스크롤 이동
  setTimeout(() => {
    const cards = document.querySelectorAll('#books-list-container .book-card');
    if (cards[targetIndex]) {
      // 실제 스크롤 컨테이너(.library-main-content) 기준으로 이동
      // 레이아웃이 바뀌어도 동작하도록 window 스크롤은 fallback으로만 사용
      const mainContent = document.querySelector('.library-main-content');
      if (mainContent && mainContent.scrollHeight > mainContent.clientHeight) {
        const cardRect = cards[targetIndex].getBoundingClientRect();
        const mainRect = mainContent.getBoundingClientRect();
        const relativeTop = cardRect.top - mainRect.top;
        const y = Math.max(0, mainContent.scrollTop + relativeTop - 80);
        mainContent.scrollTo({ top: y, behavior: 'smooth' });
      } else {
        const y = cards[targetIndex].getBoundingClientRect().top + window.scrollY - 80;
        window.scrollTo({ top: y, behavior: 'smooth' });
      }
      
      // 사용자에게 시각적 피드백 제공 (깜빡임 효과)
      cards[targetIndex].style.transition = 'box-shadow 0.3s ease';
      cards[targetIndex].style.boxShadow = '0 0 15px rgba(168, 85, 247, 0.8)';
      setTimeout(() => {
        cards[targetIndex].style.boxShadow = '';
      }, 1500);
    }
  }, 50);
}
