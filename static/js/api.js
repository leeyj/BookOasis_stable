// api.js – 서버와 통신하는 함수들
import { state } from './state.js';

async function safeFetch(url, options = {}) {
  const res = await fetch(url, options);
  if (res.status === 401) {
    console.warn('[API] 401 Unauthorized received. Redirecting to /login');
    window.location.href = '/login';
    throw new Error('Unauthorized');
  }
  return res;
}

// 장르/태그 필터 결합 방식: 기본 AND, 'or'일 때만 서버에 전달 (필터가 2개 이상일 때만 의미가 있다)
function filterModeQuery(genres, tags) {
  return state.filterMode === 'or' && (genres.length + tags.length) > 1 ? '&filter_mode=or' : '';
}

export async function fetchLibraries(type) {
  const res = await safeFetch(`/api/media/libraries?type=${type}&_=${Date.now()}`, {cache: 'no-store'});
  return res.json();
}

function readFilterQuery(readFilter) {
  return readFilter ? `&read_filter=${encodeURIComponent(readFilter)}` : '';
}

export async function fetchBooksList({type, libraryId, page, limit, append, search, sort, genres = [], tags = [], groupBy, authorKey, readFilter = ''}) {
  const searchQuery = search ? `&search=${encodeURIComponent(search)}` : '';
  const sortQuery = sort ? `&sort=${sort}` : '';
  const genresQuery = genres.length > 0 ? `&genres=${encodeURIComponent(genres.join(','))}` : '';
  const tagsQuery = tags.length > 0 ? `&tags=${encodeURIComponent(tags.join(','))}` : '';
  const modeQuery = filterModeQuery(genres, tags);
  const groupByQuery = groupBy ? `&group_by=${encodeURIComponent(groupBy)}` : '';
  const authorKeyQuery = authorKey ? `&author_key=${encodeURIComponent(authorKey)}` : '';
  const url = `/api/media/list?type=${type}&library_id=${libraryId}&page=${page}&limit=${limit}${searchQuery}${sortQuery}${genresQuery}${tagsQuery}${modeQuery}${groupByQuery}${authorKeyQuery}${readFilterQuery(readFilter)}&_=${Date.now()}`;
  const res = await safeFetch(url, {cache: 'no-store'});
  return res.json();
}

export async function fetchCardInfo({type, bookId, seriesName, libraryId}) {
  const params = new URLSearchParams({type});
  if (seriesName) params.set('series_name', seriesName);
  else if (bookId) params.set('book_id', bookId);
  if (libraryId) params.set('library_id', libraryId);
  const res = await safeFetch(`/api/media/card-info?${params.toString()}`, {cache: 'no-store'});
  return res.json();
}

export async function fetchSearchOverlay({type, libraryId, query}) {
  const url = `/api/media/search/overlay?type=${type}&library_id=${libraryId}&q=${encodeURIComponent(query)}&_=${Date.now()}`;
  const res = await safeFetch(url, {cache: 'no-store'});
  return res.json();
}

export async function fetchJumpPosition({type, libraryId, search, sort, genres = [], tags = [], char, limit, groupBy, authorKey, readFilter = ''}) {
  const searchQuery = search ? `&search=${encodeURIComponent(search)}` : '';
  const sortQuery = sort ? `&sort=${sort}` : '';
  const genresQuery = genres.length > 0 ? `&genres=${encodeURIComponent(genres.join(','))}` : '';
  const tagsQuery = tags.length > 0 ? `&tags=${encodeURIComponent(tags.join(','))}` : '';
  const modeQuery = filterModeQuery(genres, tags);
  const groupByQuery = groupBy ? `&group_by=${encodeURIComponent(groupBy)}` : '';
  const authorKeyQuery = authorKey ? `&author_key=${encodeURIComponent(authorKey)}` : '';
  const url = `/api/media/list/jump?type=${type}&library_id=${libraryId}&limit=${limit}${searchQuery}${sortQuery}${genresQuery}${tagsQuery}${modeQuery}${groupByQuery}${authorKeyQuery}${readFilterQuery(readFilter)}&char=${encodeURIComponent(char)}&_=${Date.now()}`;
  const res = await safeFetch(url, {cache: 'no-store'});
  return res.json();
}

export async function fetchBooksTotals({type, libraryId, search, genres = [], tags = [], readFilter = ''}) {
  const searchQuery = search ? `&search=${encodeURIComponent(search)}` : '';
  const genresQuery = genres.length > 0 ? `&genres=${encodeURIComponent(genres.join(','))}` : '';
  const tagsQuery = tags.length > 0 ? `&tags=${encodeURIComponent(tags.join(','))}` : '';
  const modeQuery = filterModeQuery(genres, tags);
  const url = `/api/media/list-totals?type=${type}&library_id=${libraryId}${searchQuery}${genresQuery}${tagsQuery}${modeQuery}${readFilterQuery(readFilter)}&_=${Date.now()}`;
  const res = await safeFetch(url, {cache: 'no-store'});
  return res.json();
}

export async function fetchAllBooksList(type, libraryId) {
  const url = `/api/media/all-list?type=${type}&library_id=${libraryId}&_=${Date.now()}`;
  const res = await fetch(url, {cache: 'no-store'});
  return res.json();
}

export async function fetchReadingHistory(type) {
  const res = await fetch(`/api/media/history?type=${type}&_=${Date.now()}`, {cache: 'no-store'});
  return res.json();
}

export async function fetchSmartRecommendations(type, seriesName, libraryId) {
  const libQuery = libraryId ? `&library_id=${encodeURIComponent(libraryId)}` : '';
  const res = await fetch(`/api/media/recommendations?type=${type}&series_name=${encodeURIComponent(seriesName)}${libQuery}&_=${Date.now()}`, {cache: 'no-store'});
  return res.json();
}

// 도서 상세 페이지 사이드바에 마운트할 활성화된 위젯(플러그인)의 데이터를 한 번에 조회
// (예전 "이 작가의 다른 도서"는 sample_plugins/metadata/author_other_books 플러그인으로 분리됨)
export async function fetchDetailSidebarWidgets(type, seriesName, libraryId) {
  const libQuery = libraryId ? `&library_id=${encodeURIComponent(libraryId)}` : '';
  const res = await fetch(`/api/media/detail-sidebar-widgets?type=${type}&series_name=${encodeURIComponent(seriesName)}${libQuery}&_=${Date.now()}`, {cache: 'no-store'});
  return res.json();
}

// 상세 페이지 헤더의 정적 점수 별을 대체할 커뮤니티 별점 위젯 조회 (활성 provider 없으면
// success:false로 응답 - 프론트는 이 경우 기존 정적 별을 그대로 둔다)
export async function fetchRatingWidget(type, context) {
  const params = new URLSearchParams({
    type,
    series_name: context.seriesName || '',
    library_id: context.libraryId || '',
    book_id: context.bookId || '',
    author: context.author || '',
    isbn: context.isbn || '',
  });
  const res = await fetch(`/api/media/rating-widget?${params.toString()}&_=${Date.now()}`, {cache: 'no-store'});
  return res.json();
}

export async function submitRating(type, context, rating) {
  const res = await fetch('/api/media/rating-widget/submit', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      type,
      series_name: context.seriesName || '',
      library_id: context.libraryId || '',
      book_id: context.bookId || '',
      author: context.author || '',
      isbn: context.isbn || '',
      rating,
    }),
  });
  return res.json();
}

export async function fetchMediaDetail(type, libraryId, series, representativeBookId = null) {
  let url = `/api/media/detail?type=${type}&library_id=${libraryId}&series=${encodeURIComponent(series)}`;
  if (representativeBookId) {
    url += `&representative_book_id=${encodeURIComponent(representativeBookId)}`;
  }
  url += `&_=${Date.now()}`;
  const res = await fetch(url, {cache: 'no-store'});
  return res.json();
}

// 도서 상세페이지 본문을 대체하는 플러그인(detail_view)의 UI 번들 조회
export async function fetchPluginDetailUiBundle(pluginId) {
  const res = await fetch(`/api/media/plugins/${encodeURIComponent(pluginId)}/detail-ui`, {cache: 'no-store'});
  return res.json();
}

// 그리드 카드 '...' 정보 팝업용: 제목/실제경로/도서 수/파일 크기 조회
export async function fetchBookCardInfo(type, { bookId, seriesName, libraryId } = {}) {
  const params = new URLSearchParams({ type });
  if (bookId) params.set('book_id', bookId);
  if (seriesName) params.set('series_name', seriesName);
  if (libraryId !== undefined && libraryId !== null && libraryId !== '') params.set('library_id', libraryId);
  const res = await fetch(`/api/media/card-info?${params.toString()}`, {cache: 'no-store'});
  return res.json();
}

export async function fetchMetaRecommend(type, series) {
  const res = await fetch(`/api/media/meta/recommend?type=${type}&series=${encodeURIComponent(series)}`);
  return res.json();
}

export async function copyMetadata(formData) {
  const res = await fetch('/api/media/meta/copy', {
    method: 'POST',
    body: formData
  });
  return res.json();
}

export async function fetchStream(params) {
  const url = `/api/media/stream?${new URLSearchParams(params).toString()}`;
  return fetch(url);
}

export async function addLibrary(formData) {
  const res = await safeFetch('/api/media/libraries/add', {
    method: 'POST',
    body: formData
  });
  return res.json();
}

export async function editLibrary(formData) {
  const res = await safeFetch('/api/media/libraries/edit', {
    method: 'POST',
    body: formData
  });
  return res.json();
}

export async function deleteLibrary(formData) {
  const res = await safeFetch('/api/media/libraries/delete', {
    method: 'POST',
    body: formData
  });
  // 리버스 프록시 타임아웃(504 HTML)이면 JSON 파싱이 실패해 원인 없이 "서버 연결 오류"만 떴다 -
  // 상태 코드를 그대로 돌려준다(서버 쪽 삭제는 계속 진행 중일 수 있다).
  try {
    return await res.json();
  } catch (e) {
    return {success: false, error: `HTTP ${res.status} ${res.statusText}`.trim()};
  }
}

export async function moveLibraries(items, type) {
  const res = await safeFetch('/api/media/libraries/move', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({type, items})
  });
  return res.json();
}

export async function moveLibraryGroups(items, type) {
  const res = await safeFetch('/api/media/library-groups/move', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({type, items})
  });
  return res.json();
}

export async function assignPluginGroups(items, type) {
  const res = await safeFetch('/api/media/plugin-groups/assign', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({type, items})
  });
  return res.json();
}

// 카테고리 속성(만화/도서/잡지 등) 종류 관리 (관리자 전용)
export async function addLibraryKind(formData) {
  const res = await safeFetch('/api/media/library-kinds/add', {method: 'POST', body: formData});
  return res.json();
}

export async function editLibraryKind(formData) {
  const res = await safeFetch('/api/media/library-kinds/edit', {method: 'POST', body: formData});
  return res.json();
}

export async function deleteLibraryKind(formData) {
  const res = await safeFetch('/api/media/library-kinds/delete', {method: 'POST', body: formData});
  return res.json();
}

export async function addLibraryGroup(formData) {
  const res = await safeFetch('/api/media/library-groups/add', {method: 'POST', body: formData});
  return res.json();
}

export async function editLibraryGroup(formData) {
  const res = await safeFetch('/api/media/library-groups/edit', {method: 'POST', body: formData});
  return res.json();
}

export async function deleteLibraryGroup(formData) {
  const res = await safeFetch('/api/media/library-groups/delete', {method: 'POST', body: formData});
  return res.json();
}

export async function updateBookCoverAlign(bookId, type, align) {
  console.log(`[CoverAlign-API] updateBookCoverAlign 호출: bookId=${bookId}, type=${type}, align=${align}`);
  const formData = new FormData();
  formData.append('type', type);
  formData.append('align', align);
  const res = await fetch(`/api/media/books/${bookId}/cover-align`, {
    method: 'POST',
    body: formData
  });
  return res.json();
}

export async function toggleFavorite(type, bookId, isFavorite) {
  console.log(`[Favorite-API] toggleFavorite 호출: type=${type}, bookId=${bookId}, isFavorite=${isFavorite}`);
  const formData = new FormData();
  formData.append('type', type);
  formData.append('is_favorite', isFavorite ? 1 : 0);
  const res = await fetch(`/api/media/books/${bookId}/favorite`, {
    method: 'POST',
    body: formData
  });
  const data = await res.json();
  console.log(`[Favorite-API] toggleFavorite 서버 응답:`, data);
  return data;
}

export async function toggleSeriesFavorite(type, seriesName, isFavorite, libraryId = null) {
  console.log(`[Favorite-API] toggleSeriesFavorite 호출: type=${type}, seriesName="${seriesName}", isFavorite=${isFavorite}, libraryId=${libraryId}`);
  const formData = new FormData();
  formData.append('type', type);
  formData.append('series_name', seriesName);
  formData.append('is_favorite', isFavorite ? 1 : 0);
  // Same-named series in other categories must not be toggled too.
  if (/^\d+$/.test(String(libraryId ?? ''))) formData.append('library_id', String(libraryId));
  const res = await fetch(`/api/media/series/favorite`, {
    method: 'POST',
    body: formData
  });
  const data = await res.json();
  console.log(`[Favorite-API] toggleSeriesFavorite 서버 응답:`, data);
  return data;
}

window.toggleFavoriteAction = async function (bookId, isFavorite) {
  return toggleFavorite(state.currentLibraryType || 'general', bookId, isFavorite);
};

window.toggleSeriesFavoriteAction = async function (seriesName, isFavorite, libraryId = null) {
  return toggleSeriesFavorite(state.currentLibraryType || 'general', seriesName, isFavorite, libraryId);
};

export async function toggleAuthorFavorite(type, authorKey, isFavorite) {
  console.log(`[Favorite-API] toggleAuthorFavorite 호출: type=${type}, authorKey="${authorKey}", isFavorite=${isFavorite}`);
  const formData = new FormData();
  formData.append('type', type);
  formData.append('author_key', authorKey);
  formData.append('is_favorite', isFavorite ? 1 : 0);
  const res = await fetch(`/api/media/author/favorite`, {
    method: 'POST',
    body: formData
  });
  const data = await res.json();
  console.log(`[Favorite-API] toggleAuthorFavorite 서버 응답:`, data);
  return data;
}

window.toggleAuthorFavoriteAction = async function (authorKey, isFavorite) {
  return toggleAuthorFavorite(state.currentLibraryType || 'general', authorKey, isFavorite);
};

export async function scanSingleBook(type, bookId) {
  const formData = new FormData();
  formData.append('type', type);
  const res = await fetch(`/api/media/books/${bookId}/scan`, {
    method: 'POST',
    body: formData
  });
  return res.json();
}

// scope: 'book'(넘긴 ID 그대로) | 'series'(각 ID가 속한 시리즈의 모든 권으로 서버가 확장)
export async function enqueueBatchBookScan(type, bookIds, { scope = 'book' } = {}) {
  const res = await fetch('/api/media/books/scan-batch', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ type, book_ids: bookIds, scope })
  });
  return res.json();
}

export async function unlockMetadata(type, seriesName, libraryId, bookId) {
  const formData = new FormData();
  formData.append('type', type || 'general');
  if (seriesName) formData.append('series_name', seriesName);
  if (libraryId) formData.append('library_id', libraryId);
  if (bookId) formData.append('book_id', bookId);
  const res = await fetch('/api/media/unlock-metadata', {
    method: 'POST',
    body: formData
  });
  return res.json();
}

export async function markBookAsUnread(type, bookId, options = {}) {
  const res = await fetch('/api/media/unread', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      db_type: type,
      book_id: bookId,
      scope: options.scope || 'book',
      series_name: options.seriesName || '',
      library_id: options.libraryId ?? null,
    })
  });
  return res.json();
}

export async function markBookAsRead(type, bookId, options = {}) {
  const res = await fetch('/api/media/read', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      db_type: type,
      book_id: bookId,
      scope: options.scope || 'book',
      series_name: options.seriesName || '',
      library_id: options.libraryId ?? null,
    })
  });
  return res.json();
}

export async function markSeriesAsCompleted(type, bookIds, options = {}) {
  const payload = {
    db_type: type,
    book_ids: Array.isArray(bookIds) ? bookIds : [],
  };

  if (options && options.audiobook_id != null) {
    payload.audiobook_id = options.audiobook_id;
  }
  if (options && Array.isArray(options.track_ids)) {
    payload.track_ids = options.track_ids;
  }

  const res = await fetch('/api/media/series/complete', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify(payload)
  });
  return res.json();
}

export async function fetchLibrarySchedules(type) {
  const res = await fetch(`/api/media/libraries/schedules?type=${type}`);
  return res.json();
}

export async function triggerLibraryScan(type, libraryId, force = false) {
  const formData = new FormData();
  formData.append('type', type);
  formData.append('force', force ? 'true' : 'false');
  const res = await fetch(`/api/media/libraries/${libraryId}/scan`, {
    method: 'POST',
    body: formData
  });
  return res.json();
}

export async function triggerAllLibrariesScan(type, force = false, groupId = null) {
  const formData = new FormData();
  formData.append('type', type);
  formData.append('force', force ? 'true' : 'false');
  if (groupId !== null && groupId !== undefined && groupId !== '') {
    formData.append('group_id', groupId);
  }
  const res = await fetch(`/api/media/libraries/scan-all`, {
    method: 'POST',
    body: formData
  });
  return res.json();
}

export async function triggerLibraryCoversScan(type, libraryId) {
  const formData = new FormData();
  formData.append('type', type);
  const res = await fetch(`/api/media/libraries/${libraryId}/scan-covers`, {
    method: 'POST',
    body: formData
  });
  return res.json();
}

export async function triggerLibraryLazyScan(type, libraryId) {
  const formData = new FormData();
  formData.append('type', type);
  const res = await fetch(`/api/media/libraries/${libraryId}/lazy-scan`, {
    method: 'POST',
    body: formData
  });
  return res.json();
}

export async function triggerBooksLazyScan(type, bookIds) {
  const res = await fetch('/api/media/books/lazy-scan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ type, book_ids: bookIds })
  });
  return res.json();
}

export async function triggerSeriesLazyScan(type, libraryId, seriesName) {
  const res = await fetch('/api/media/books/lazy-scan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ type, library_id: libraryId, series_name: seriesName })
  });
  return res.json();
}

export async function cancelLibraryScan(type, libraryId) {
  const formData = new FormData();
  formData.append('type', type);
  const res = await fetch(`/api/media/libraries/${libraryId}/cancel-scan`, {
    method: 'POST',
    body: formData
  });
  return res.json();
}

export async function updateLibrarySchedule(type, libraryId, cronSchedule, vfsRefresh = 'false', rcloneRcUrl = '') {
  const formData = new FormData();
  formData.append('type', type);
  formData.append('cron_schedule', cronSchedule);
  formData.append('vfs_refresh_before_scan', vfsRefresh);
  formData.append('rclone_rc_url', rcloneRcUrl);
  const res = await fetch(`/api/media/libraries/${libraryId}/schedule`, {
    method: 'POST',
    body: formData
  });
  return res.json();
}

export async function updateLibraryScheduleEnabled(type, libraryId, enabled) {
  const formData = new FormData();
  formData.append('type', type);
  formData.append('enabled', enabled ? '1' : '0');
  const res = await fetch(`/api/media/libraries/${libraryId}/schedule-enabled`, {
    method: 'POST',
    body: formData
  });
  return res.json();
}

export async function fetchSystemSettings() {
  const res = await fetch('/api/media/settings');
  return res.json();
}

// 관리자 여부와 무관하게 모든 로그인 사용자가 조회 가능한 공개 UI 설정값
// (사이드바 표시, 스마트 추천 사용 여부 등 화면 동작에 필요한 값만 포함)
export async function fetchPublicUiSettings() {
  const res = await fetch('/api/media/settings/public');
  return res.json();
}

// 호출한 사용자 본인의 설정 오버라이드 + 전역 기본값을 병합한 유효값 조회
export async function fetchUserSettings() {
  const res = await fetch('/api/media/settings/user');
  return res.json();
}

// 호출한 사용자 본인의 설정 오버라이드 저장 (허용 목록 내 키만 서버에서 수락)
export async function updateUserSetting(key, value) {
  const formData = new FormData();
  formData.append('key', key);
  formData.append('value', value);
  const res = await fetch('/api/media/settings/user', {
    method: 'POST',
    body: formData
  });
  return res.json();
}

// 홈 화면 플러그인 배치 모드일 때의 위젯 순서/숨김 상태 조회 (꺼져 있으면 mode:'classic')
export async function fetchHomeLayout(dbType) {
  const res = await fetch(`/api/media/home-layout?type=${dbType}`);
  return res.json();
}

// themes/*.yaml 검증 통과분의 id/label 목록 (테마 선택 드롭다운 동적 렌더링용)
export async function fetchCustomThemes() {
  const res = await fetch('/api/media/settings/custom-themes');
  return res.json();
}

// themes/ 디렉토리 다시 스캔 (관리자 전용)
export async function rescanCustomThemes() {
  const res = await fetch('/api/media/settings/custom-themes/rescan', { method: 'POST' });
  return res.json();
}

// 기본 커버 경로(./covers)에 남은 파일을 현재 설정된 커버 저장 루트로 이관 시작 (관리자 전용)
export async function migrateCoverStorage() {
  const res = await fetch('/api/media/settings/cover-storage/migrate', { method: 'POST' });
  return res.json();
}

// 커버 이관 진행상황 조회 (관리자 전용)
export async function fetchCoverStorageMigrateStatus() {
  const res = await fetch('/api/media/settings/cover-storage/migrate/status');
  return res.json();
}

export async function fetchMetadataPlugins() {
  const res = await fetch('/api/media/metadata/plugins');
  return res.json();
}

export async function fetchMetadataPluginsForManagement() {
  const res = await fetch('/api/media/metadata/plugins/manage');
  return res.json();
}

export async function searchMetadata(type, query, source) {
  const sourceParam = source ? `&source=${encodeURIComponent(source)}` : '';
  const res = await fetch(`/api/media/books/search-metadata?type=${type}&query=${encodeURIComponent(query)}${sourceParam}`);
  return res.json();
}

export async function applyMetadata(type, bookId, itemData, source) {
  const res = await fetch(`/api/media/books/${bookId}/apply-metadata`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      type: type,
      source: source,
      item_data: itemData
    })
  });
  return res.json();
}



export async function updateSystemSetting(key, value) {
  const formData = new FormData();
  formData.append('key', key);
  formData.append('value', value);
  const res = await fetch('/api/media/settings', {
    method: 'POST',
    body: formData
  });
  return res.json();
}

export async function toggleMetadataPlugin(type, pluginId, enabled) {
  const formData = new FormData();
  formData.append('type', type);
  formData.append('plugin_id', pluginId);
  formData.append('enabled', enabled ? '1' : '0');
  const res = await fetch('/api/media/metadata/plugins/toggle', {
    method: 'POST',
    body: formData
  });
  return res.json();
}

export async function saveMetadataPluginConfig(type, pluginId, configData) {
  const res = await fetch('/api/media/metadata/plugins/save-config', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      type: type,
      plugin_id: pluginId,
      config: configData
    })
  });
  return res.json();
}

export async function sampleUpdateMetadataPlugin(pluginId) {
  const res = await fetch('/api/media/metadata/plugins/sample-update', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      plugin_id: pluginId
    })
  });
  return res.json();
}

export async function fetchSamplePlugins() {
  const res = await fetch('/api/media/metadata/plugins/samples');
  return res.json();
}

export async function installSamplePlugin(pluginId) {
  const res = await fetch('/api/media/metadata/plugins/install-from-sample', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      plugin_id: pluginId
    })
  });
  return res.json();
}

export async function editMediaDetail(formData) {
  const res = await fetch('/api/media/detail/edit', {
    method: 'POST',
    body: formData
  });
  return res.json();
}

export async function fetchScanReports(libraryId, type = 'general') {
  const res = await fetch(`/api/media/libraries/${libraryId}/reports?type=${encodeURIComponent(type)}`);
  return res.json();
}

export async function fetchReportDetail(filename) {
  const res = await fetch(`/api/media/libraries/reports/view?file=${encodeURIComponent(filename)}`);
  return res.json();
}

export async function triggerLazyScan() {
  const res = await fetch('/api/media/settings/trigger-lazy-scan', {
    method: 'POST'
  });
  return res.json();
}

// "스마트 추천" 화면에 플러그인이 덧붙이는 섹션 데이터 조회 (smart_recommend_widget 계약).
// get_detail_sidebar_data와 동일한 items 스키마(book_id/cover/series_name/library_id/file_format)를 공유한다.
export async function fetchSmartRecommendWidgets(type, seriesName, libraryId) {
  const libQuery = libraryId ? `&library_id=${encodeURIComponent(libraryId)}` : '';
  const res = await fetch(`/api/media/smart-recommend-widgets?type=${type}&series_name=${encodeURIComponent(seriesName)}${libQuery}`, { cache: 'no-store' });
  return res.json();
}

export async function checkVaapiSupport(devicePath) {
  const query = devicePath ? `?device=${encodeURIComponent(devicePath)}` : '';
  const res = await fetch(`/api/media/videos/check-vaapi${query}`, { cache: 'no-store' });
  return res.json();
}

export async function fetchTags(type, libraryId) {
  const libQuery = libraryId ? `&library_id=${libraryId}` : '';
  const res = await fetch(`/api/media/tags?type=${type}${libQuery}`);
  return res.json();
}

export async function fetchGenres(type, libraryId) {
  const libQuery = libraryId ? `&library_id=${libraryId}` : '';
  const res = await fetch(`/api/media/genres?type=${type}${libQuery}`);
  return res.json();
}

export async function fetchBookContextMenuPluginItems(type, context) {
  const res = await fetch('/api/media/context-menu/book/plugins', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      type,
      context: context || {}
    })
  });
  return res.json();
}

export async function runBookContextMenuPluginAction(type, pluginId, actionId, context) {
  const res = await fetch('/api/media/context-menu/book/plugins/action', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      type,
      plugin_id: pluginId,
      action_id: actionId,
      context: context || {}
    })
  });
  return res.json();
}

export async function fetchAnnotationContextMenuPluginItems(type, context) {
  const res = await fetch('/api/media/context-menu/annotation/plugins', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      type,
      context: context || {}
    })
  });
  return res.json();
}

export async function runAnnotationContextMenuPluginAction(type, pluginId, actionId, context) {
  const res = await fetch('/api/media/context-menu/annotation/plugins/action', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      type,
      plugin_id: pluginId,
      action_id: actionId,
      context: context || {}
    })
  });
  return res.json();
}
