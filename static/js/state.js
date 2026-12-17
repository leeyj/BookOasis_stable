// state.js – 공유 상태 정의
export const state = {
  // Time of the last wheel-driven page turn (input_controller). At the last page a wheel roll
  // opens the next-episode prompt directly instead of arming first (viewer_next_episode).
  lastWheelPageTurnAt: 0,
  // 라이브러리/타입
  currentLibraryType: 'general',
  epaperWebDevice: '', // 내 설정 "웹 받기 기기"(모델 id). 있으면 책 메뉴에 "기기용 받기"
  currentLibraryId: 'home', // 기본값: 홈 화면 (Kavita 대시보드)
  currentLibraryHideCovers: false,
  currentLibraryAspectRatio: '4:3',
  currentLibraryHideTitles: false,
  detailViewProviders: { general: 'core', adult: 'core', audiobook: 'core', video: 'core' },
  libraryGroups: [],
  libraryKinds: [],

  // 도서 데이터
  currentBooksData: [],
  allBooksData: [], // 카테고리 내 전체 도서 목록 선로드 메모리 캐시
  filteredBooksData: [], // 검색 및 정렬이 완료된 데이터 (인덱스 점프용)
  activeBookId: null,

  // 저장된 스크롤 위치 (라이브러리별)
  scrollPositions: {},

  // 페이지네이션
  currentPage: 1,
  hasMore: true,
  firstLoadedPage: 1, // 현재 그리드에 로드된 첫 페이지 번호 (초성 점프로 중간 페이지부터 로드된 경우 1보다 큼)
  hasPrevious: false, // firstLoadedPage 이전에 아직 안 불러온 페이지가 있는지
  isLoadingPrevious: false,
  isLoading: false,
  LIMIT: 60,
  searchQuery: '',
  currentSortDirection: localStorage.getItem('library_sort_direction') || 'asc', // 로컬 캐시 연동 (기본값: 오름차순)
  groupMode: localStorage.getItem('library_group_mode') || 'default', // 'default'(시리즈) | 'author'(작가별 모음)
  // 목록 보기: 'grid'(카드) | 'table'(관리자 전용 표). 표는 쓸 수 있는 곳에서만 적용된다(table_view/mode.js)
  listViewMode: localStorage.getItem('library_list_view_mode') === 'table' ? 'table' : 'grid',
  // 고정 필터 - 읽음 상태: ''(전체) | 'exclude_read'(읽은 도서 제외) | 'only_read'(읽은 도서만). 시리즈의 모든 권을 완독해야 '읽음'.
  readFilter: ['exclude_read', 'only_read'].includes(localStorage.getItem('library_read_filter')) ? localStorage.getItem('library_read_filter') : '',
  filterMode: localStorage.getItem('library_filter_mode') === 'or' ? 'or' : 'and', // 장르/태그 필터 결합 방식: 'and'(모두 포함) | 'or'(하나라도 포함)
  authorKeyFilter: '', // 작가별 카드 클릭 드릴다운용 정규화 작가 키(기본 그리드로 전환 시에만 사용)
  
  // 시스템 전역 설정
  systemSettings: {},
  hideCompletedInHistory: false,
  tagFilterSearchInAll: false,
  showTxtNoCoverInfoBanner: true,
  showSidebarCategoryAll: true,
  hddAggressiveWarmup: false,
  audioMiniPlayerMode: 'mini',
  audioRightDockDimEnabled: false,
  detailVolumeGridView: false,      // 도서 상세 목록 그리드 보기 (기본값: 리스트)
  collapseDetailGenreTags: false,   // 태그/장르 축소 (기본값: 해제)
  showContentRatingBadge: false,    // 상세페이지 콘텐츠 등급 배지 표시 (기본값: 해제)
  smartRecommendEnabled: true,      // 스마트 추천 기능 사용 여부 (기본값: 사용)
  bookRecommendEnabled: true,       // 도서 상세 사이드바 위젯(플러그인의 detail_sidebar_widget) 사용 여부 (기본값: 사용)
  homeDashboardPluginMode: false,   // 홈 화면을 코어+플러그인 위젯 혼합 배치 모드로 전환 (기본값: 클래식 고정 레이아웃)

  detailSeriesName: '',
  detailBookIds: [],
  detailLibraryId: null,
  detailRepresentativeBookId: null,
  detailDisplayTitle: '',
  
  // 로그인 사용자 세션 정보
  currentUser: {
    username: '',
    role: ''
  }
};
