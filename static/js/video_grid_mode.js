// video_grid_mode.js – 영상 강좌가 공용 도서 목록과 다르게 움직이는 지점을 한 곳에서 판정한다 (DOM·state 의존 없음).
import { stripLeadingBracketTags } from './series_display.js';

const SHARED_GRID_IDS = ['all', 'history', 'favorite'];
const CHOSEONG = 'ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ';

// 영상 강좌의 개별 카테고리는 전용 그리드(video_library.js)를 쓴다. 전체보기/즐겨찾기/히스토리는 공용 목록 그대로.
export function isVideoCourseGrid(type, libraryId) {
  const id = String(libraryId ?? '');
  return type === 'video' && /^\d+$/.test(id) && !SHARED_GRID_IDS.includes(id);
}

// 영상에는 작가 정보가 없어 작가별 보기는 늘 빈 화면이 된다. 도서에서 고른 설정은 남겨 두고 영상에서만 무시한다.
export function effectiveGroupMode(type, groupMode) {
  return type !== 'video' && groupMode === 'author' ? 'author' : 'default';
}

// 서버 services/series_service.py의 _get_initial과 같은 분류
export function getInitial(text) {
  const ch = String(text || '').trim().charAt(0);
  const code = ch.charCodeAt(0);
  if (code >= 0xac00 && code <= 0xd7a3) return CHOSEONG[Math.floor((code - 0xac00) / 588)];
  if (code >= 0x3131 && code <= 0x314e) return ch;
  return /^[a-z]$/i.test(ch) ? ch.toUpperCase() : '#';
}

// 전용 그리드는 [태그]를 포함한 제목순이라, 제목이 그 글자로 바로 시작하는 카드를 먼저 찾고 없으면 태그를 뗀 제목으로 찾는다.
export function findTitleIndexByInitial(titles, char) {
  const direct = titles.findIndex((title) => getInitial(title) === char && !/^\s*[[{]/.test(String(title || '')));
  if (direct !== -1) return direct;
  return titles.findIndex((title) => getInitial(stripLeadingBracketTags(title)) === char);
}
