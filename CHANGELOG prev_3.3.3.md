# CHANGELOG
## v3.3.3
- (new) 듣기에서 책 끝까지 들으면 "책을 끝까지 읽었습니다"라고 음성으로 알림: 화면을 끈 채 들을 때도 끝난 것을 알 수 있음(듣던 목소리로 생성, 서버에서 미리 만든 음성만 들어 모델을 받지 않은 경우는 알림 없음) | Listen now says "책을 끝까지 읽었습니다" (you have reached the end) aloud when the book ends, so you know even with the screen off. It uses the voice you were listening to; if you only heard server pre-generated audio and the model was never loaded, there is no spoken notice
- (fix) 작가별 보기에서 오른쪽 초성(ㄱ~ㅎ)을 누르면 빈 화면이 되거나 엉뚱한 곳으로 가던 문제: 시리즈 목록 기준으로 계산한 페이지를 작가 목록에 쓰고 있었음. 이동할 때 전체 목록을 따로 다시 읽던 부하도 없앰 | In the by-author view, the index letters on the right opened an empty page or the wrong place, because the page was computed from the series list. The jump also no longer reads the full list a second time
- (fix) 영상 강좌에서 작가별 보기가 켜져 있으면 빈 화면이 되던 문제(영상에는 작가 정보가 없어 전환 버튼을 숨김), 카테고리에서 초성을 누르거나 스캔이 끝나면 강좌 카드가 도서 카드로 바뀌던 문제. 초성은 그 강좌로 스크롤하고, 골라 둔 정렬은 다시 불러와도 유지 | Video courses showed an empty page when the by-author view was on (courses have no author, so the switch is now hidden), and index letters or a finished scan replaced the course cards with book cards. Letters now scroll to the course, and the chosen sort is kept on reload
## v3.3.2
- (fix) 만화 페이지 모드에서 너비맞춤이면 마우스 휠로 페이지가 넘어가지 않던 문제: 휠로 페이지 안을 스크롤하다 맨 아래(맨 위)에서 한 번 더 굴리면 다음(이전) 페이지로 넘어감. 이전 페이지는 그 페이지 맨 아래부터 보임 | Comics in page mode with fit-to-width did not turn pages with the mouse wheel. The wheel now scrolls within the page and turns to the next (previous) page with one more roll at the bottom (top); the previous page opens at its bottom
- (fix) 마우스 휠로 다음 권으로 넘어가지 못하던 문제: 마지막 페이지에서 휠을 한 번 굴리면 "다음 편 이어서 보기" 창이 뜨고, 창에서 아래로 굴리면 이어서 보기, 위로 굴리면 닫기(창이 뜬 뒤 새로 굴린 휠만 반영) | The mouse wheel could not move on to the next volume. At the last page one roll opens the "continue to next episode" prompt; on the prompt, rolling down continues and rolling up closes it (only a new roll after it opens counts)
- (change) Docker 이미지의 Python을 3.10에서 3.12로 올림: 3.10 지원 종료(2026-10), 이미지 처리 라이브러리 Pillow가 메모리 버그를 고친 13.x로 올라감. 네이티브 설치는 지금처럼 3.10 이상 | Docker image Python raised from 3.10 to 3.12: 3.10 reached end of life (2026-10), and Pillow moves to 13.x with memory-bug fixes. Native installs still need 3.10 or later
- (change) 플러그인 외부 라이브러리를 Python 버전별 폴더(`libs/py312/`)에 설치: 이미지를 올려도 옛 Python용 라이브러리를 그대로 쓰던 문제. 업데이트 후 첫 기동 때 외부 라이브러리를 쓰는 플러그인은 다시 받느라 느려질 수 있고 인터넷 연결이 필요함. 기존 `libs/`는 남겨 두어 이전 이미지로 되돌려도 동작 | Plugin packages now install into a folder per Python version (`libs/py312/`), so an image upgrade no longer reuses packages built for the old Python. After updating, plugins with external packages reinstall them on first start (slower, needs internet). The old `libs/` is kept so rolling back still works
## v3.3.1
- (fix) 듣기(Phonon): "3명 → 세 명", "오후 3:40 → 오후 세 시 사십 분", "2~3명 → 두세 명"처럼 읽는 법이 분명한 숫자만 한글로 풀어 읽음 | Listen (Phonon): numbers with one clear Korean reading (people, ages, hours, clock times, "~" ranges) are now spelled out before synthesis
## v3.3.0
- (fix) 듣기: 기기에 따라 장애가 잦던 Phonon의 WebGPU를 빼고 CPU로만 생성. Phonon을 못 불러와 Supertonic 3으로 넘어갈 때도 CPU 사용(Supertonic 3을 직접 고른 경우는 그대로) | Listen: Phonon now generates on the CPU only; WebGPU failed on many devices. The Supertonic 3 fallback also uses the CPU (unchanged when Supertonic 3 is selected)
## v3.2.9
- (feat) 듣기 기본 엔진을 Gradium Phonon 40M 한국어로 변경: 더 자연스러운 낭독, 모델 약 75MB(CC BY-NC 4.0, 비상업적 이용만). 환경설정 → 일반 → 듣기에서 Supertonic 3으로 바꿀 수 있고, 불러오기에 실패하면 Supertonic 3. Phonon을 쓰는 동안 서버 미리 만들기는 꺼짐 | Listen now uses the Gradium Phonon 40M Korean engine by default: more natural narration, model about 75MB (CC BY-NC 4.0, non-commercial use only). Switch to Supertonic 3 in Settings → General → Listening; Supertonic 3 is also used if Phonon fails to load. Server pre-generation is off while Phonon is used
- (fix) 스캔 중 이미지 서버가 한 번 응답하지 않으면 같은 서버의 나머지 URL 표지를 받아 보지도 않고 영구 실패로 기록해 음악 앨범 표지가 대량으로 빠지던 문제: 이제 잠시 쉬었다 다시 시도하고 실패 기록은 남기지 않음. 같은 서버에는 초당 2건까지만 요청. 예전에 남은 실패 기록은 다음 일반 스캔이 한 번 다시 받아 복구하고, 표지 새로고침은 URL 표지 중 빠진 것만 받음 | When an image host failed to answer once during a scan, the rest of its URL covers were marked as permanently failed without a try, so many music album covers went missing. The scan now pauses and retries that host without marking failures, and sends at most 2 requests per second to one host. Old failure records are retried once by the next normal scan, and Refresh covers only downloads missing URL covers
## v3.2.8
- (fix) 오디오북·영상 카테고리에서 "표지 새로고침"을 누르면 같은 번호의 일반 도서 카테고리 표지를 다시 만들던 문제: 이제 그 카테고리의 표지 소스(폴더 이미지 → 메타 URL → metadata.json 내장 표지)를 다시 고르고 표지를 새로 만듦(곡·회차 파일은 읽지 않음) | "Refresh covers" on an audiobook or video category rebuilt the covers of the general book category with the same ID. It now re-picks that category's cover sources (folder image → metadata URL → embedded metadata.json cover) and rebuilds the covers, without reading track or episode files
- (feat) 표지 새로고침도 "스캔 중단"으로 멈출 수 있음(도서·오디오북·영상 강좌, 카테고리 메뉴와 대기열 화면). 멈추기 전에 만든 표지는 남음 | "Refresh covers" can now be stopped with "Cancel scan" (books, audiobooks, video courses; category menu and queue panel). Covers made before the stop are kept
## v3.2.7
- (fix) 같은 이름의 작품이 여러 카테고리에 있을 때 한 곳에서 즐겨찾기하면 다른 카테고리의 작품도 함께 즐겨찾기되던 문제 | Favoriting a series also favorited same-named series in other categories
- (security) OPDS 목록에 권한 없는 카테고리의 책(표지 포함)이 보이던 문제: 받기는 막혔지만 카테고리·시리즈·권 목록과 신규 추가에는 모두 나왔음. 이제 웹과 같은 카테고리 권한으로 거름(/opds, /app-opds) | OPDS lists showed books from categories without permission, covers included (downloads were already refused). Lists now follow the web's category permission (/opds, /app-opds)
- (security) 카테고리 권한이 다른 사용자에게 남의 목록이 보일 수 있던 문제: 전체 목록 선로드 캐시가 사용자 구분 없이 공유되고, 비슷한 시리즈 추천이 권한 없는 카테고리도 보여 주며 사용자 구분 없이 캐시됨. e-paper 피드는 권한 행이 없는 사용자에게 전체를 보여 줬음. 모두 웹 목록과 같은 규칙으로 맞춤 | Users with different category permissions could see each other's lists: the full-list preload cache was shared across users, similar-series recommendations included categories without permission and were cached for everyone, and the e-paper feed showed everything to users with no permission rows. All now follow the web list's rule
- (fix) 원격 음악 앨범이 곡을 재생하기 전까지 기본 표지로 보이던 문제: 곡 표지를 처음 보여 줄 때 그 곡의 내장 아트를 앨범 표지로 씀(원격 읽기 추가 없음) | Remote music albums showed the default cover until a track was played; the first track art shown now becomes the album cover (no extra remote reads)
## v3.2.6
- (fix) 카테고리 스캔 중단이 바로 멈추지 않던 문제: 중단을 감지해도 남은 폴더를 모두 처리한 뒤 끝났고(원격은 수십 분~수 시간), 재스캔·폴더 목록 수집·VFS 갱신 중에는 거의 감지하지 못함. 이제 2초 안에 감지하고 처리 중인 폴더만 마친 뒤 멈춤(처리한 폴더는 다음 스캔이 이어서 진행), 대기열 기록도 "취소됨" | Category scan cancel did not stop promptly: after detecting it the scan still processed every remaining folder (tens of minutes to hours on remote mounts), and rescans, folder listing and VFS refresh rarely noticed it. Cancel is now seen within 2 s and the scan stops after the folder in progress (finished folders resume on the next scan); the queue records it as cancelled
- (fix) 오디오북·영상 강좌 카테고리도 스캔 중단 지원: 전에는 스캔이 시작되면 중단을 무시하고 끝까지 돌았음. 멈추면 사라진 항목 숨김은 하지 않음(목록을 끝까지 보지 않았으므로) | Audiobook and video-course categories now honour "Cancel scan": once the scan had started it used to run to the end. A cancelled scan does not hide missing items, since it did not see the whole folder list
- (fix) 스캔이 끝난 뒤 누른 "스캔 중단"이 카테고리를 "중단 중" 상태로 남기던 문제: 실행 중인 스캔이 없으면 그렇다고 알림 | Pressing "Cancel scan" after the scan had already finished left the category in the "cancelling" state; it now reports that no scan is running
- (fix) 카테고리 경로를 바꾸거나 뺀 뒤 옛 경로의 도서가 남던 문제: 옛 경로 파일이 그대로 있으면 "대량 사라짐"으로 보류되고 알림의 휴지통 이동·7일 비우기도 되돌렸음. 이제 경로 밖 도서는 스캔 때 휴지통으로 가고(7일 뒤 삭제, 드라이브 파일은 그대로), 수정 화면에서 빠지는 경로를 알려 줌 | Books from a category path that was changed or removed stayed listed: with the old files still present the scan held them as "mass missing", and both the alert's move-to-trash and the 7-day purge restored them. Books outside the category paths now go to the trash on the next scan (deleted after 7 days; drive files untouched), and the edit form lists the paths being removed
- (change) 표지 스캔 중에는 카테고리 메뉴에 "스캔 중단"을 보이지 않음(표지 스캔은 중단을 지원하지 않음) | The category menu no longer shows "Cancel scan" during a cover scan, which cannot be cancelled

## v3.2.5
- (feat) 도서 메뉴(우클릭·길게 누르기): 읽던 권도 "읽은 상태로 변경 (완독)"으로 한 권만 완독 처리(전에는 안 읽은 권에만 나옴) | Book menu (right-click / long-press): in-progress books can now be marked finished one at a time ("Mark as Read" used to appear only for unread books)

## v3.2.4
- (perf) 도서 DB에 카테고리별 추가일 인덱스 추가: 플러그인이 카테고리 하나의 최근 추가 N권을 정렬 없이 읽음(6만 권 카테고리 약 170ms → 1ms 미만, 플러그인 가이드에 조회 예시) | Books DB: per-category added-date index, so plugins read the latest N books of one category without sorting (about 170 ms → under 1 ms in a 60k-book category; query example in the plugin guide)
- (perf) 홈 "최근 추가"(일반 사용자): 권한 있는 카테고리마다 최근 책만 골라 합쳐서, 볼 수 있는 책 전체를 읽던 문제 해결(9.2만 권 MariaDB 약 300ms → 20ms) | Home "recently added" (non-admin users): takes the newest books of each permitted category and merges them instead of reading every visible book (about 300 ms → 20 ms with 92k books on MariaDB)

## v3.2.3
- (feat) 뷰어 진단 로그: 관리자가 1시간·24시간·7일 동안 켜면 TXT/EPUB/오디오/영상 뷰어의 화면 배치 값을 `logs/client_diag.log`에 남김(본문·제목 없음, MCP `set_client_diag`) | Viewer diagnostic log: an admin turns it on for 1 h / 24 h / 7 d and TXT/EPUB/audio/video viewers write layout values to `logs/client_diag.log` (no book text or titles; MCP `set_client_diag`)
- (security) `/api/client-log`가 꺼져 있을 때도 로그인 사용자 누구나 서버 로그에 줄을 쓸 수 있던 문제: 진단 로그가 켜졌을 때만 기록, 사용자당 분당 240줄 | Any logged-in user could write lines to the server log through `/api/client-log`: it now writes only while the diagnostic log is on, 240 lines/min per user
- (change) 오디오·영상 진단 기록에서 제목·파일 주소를 뺌 | Audio/video diagnostic lines no longer include titles or file URLs
- (perf) 오디오북·영상 표지: 만들어 둔 표지를 보낼 때 원본 파일을 다시 확인하지 않아, 원격(rclone) 카테고리 스크롤이 표지당 1~2초 기다리던 문제 해결(원본 교체는 스캔 때 반영)(PR 드럼쟁이) | Audiobook/video covers: cached covers are served without re-checking the source file, so scrolling remote (rclone) categories no longer waits 1–2 s per cover (replaced covers update on scan)
- (perf) 오디오북·영상 포스터 주소(URL)는 스캔 때만 받아 두고 화면에서는 받지 않음, 실패하면 강제 재스캔 전까지 다시 받지 않음: 죽은 주소가 많은 카테고리를 열면 서버가 멈추던 문제(기존 항목은 다음 스캔 때 채움) (PR 루나) | Audiobook/video poster URLs are fetched only during scans, never while browsing, and failures are not retried until a forced rescan: categories with many dead URLs stalled the server (existing items fill in on the next scan)
- (perf) 영상 강좌 표지를 스캔 때 미리 만듦: 처음 볼 때 표지마다 약 0.3초 걸리던 문제 | Video course covers are made during scans: first views no longer take ~0.3 s per cover
- (change) 오디오북 포스터: 폴더의 `cover.jpg` 등을 메타 파일의 포스터 주소보다 먼저 씀(영상과 같은 순서, 기존 항목은 강제 재스캔 때 반영) | Audiobook posters: folder `cover.jpg` etc. now come before poster URLs from metadata files (same order as video; existing items update on a forced rescan)
- (fix) 스캔 히스토리에서 오디오북·영상 카테고리가 이름 대신 `카테고리 #번호`로 보이던 문제(PR 루나) | Scan history showed audiobook/video categories as `Category #N` instead of their names

## v3.2.2
- (perf) PDF 페이지 모드: 다음 쪽을 미리 그려 두고 방금 본 쪽을 남겨 두어, 넘길 때 기다림이 약 50~300ms에서 거의 없어짐 | PDF page mode: the next page is pre-rendered and the previous one kept, so turning no longer waits (was ~50–300 ms)
- (fix) PDF 스크롤 모드: 넘길 때마다 전체를 다시 그려 쪽이 안 넘어가거나 앞쪽으로 돌아가던 문제(Safari는 아예 안 넘어감), 이어 볼 쪽이 화면 밖에 열리던 문제(Safari), 폭을 바꾸면 다른 쪽으로 가던 문제 | PDF scroll mode: turning redrew everything so pages often didn't advance or jumped back (never advanced on Safari), resume opened off-screen (Safari), and changing the width moved to another page
- (fix) 영상 강좌 포스터: 폴더의 `poster.jpg` 등을 먼저 쓰고, 다음 `show.yaml` 포스터, `metadata.json` `cover_url` 순 (기존 강좌는 강제 재스캔 때 반영) | Video course posters: folder `poster.jpg` etc. first, then the `show.yaml` poster, then `metadata.json` `cover_url` (existing courses update on a forced rescan)
- (fix) 영상 `show.yaml`의 포스터가 목록이거나 파일 이름일 때 표시되지 않던 문제 | Video `show.yaml` posters given as a list or a file name were not shown
- (fix) 영상 회차 제목에 `S01E01 - ` 접두어가 남던 문제, `show.yaml`이 없으면 `metadata.json` 회차 제목 사용 | `S01E01 - ` prefix left in video episode titles; `metadata.json` clip titles are used when there is no `show.yaml`
- (fix) 구글 드라이브 링크 책을 받는 중 다운로드가 멈추면 서버 전체가 응답하지 않던 문제: 같은 책 요청은 20초까지만 기다리고 원본으로 읽음 | Server stopped responding when a Google Drive link book's download stalled: requests for that book now wait at most 20 s, then read the original
- (fix) 카테고리를 삭제해도 표지 파일이 남던 문제: 오디오북·영상은 포스터 폴더째, 도서는 다른 데서 쓰지 않는 표지만 지움 | Deleting a category left its cover files behind: audiobook/video poster folders are removed, and for books only covers nothing else uses
- (security) 오디오북·영상 포스터 URL(`metadata.json`·`show.yaml`)을 받을 때 내부망 주소 차단, 리다이렉트마다 재검사, 10MB 제한 | Audiobook/video poster URLs (`metadata.json`, `show.yaml`): internal addresses blocked, every redirect re-checked, 10 MB cap
- (security) e-paper 피드 받기에 웹과 같은 다운로드 권한·열람 등급 검사(없으면 `403`, 목록은 그대로) | e-paper feed downloads now check download permission and content rating like the web (`403` otherwise; lists unchanged)
- (security) OPDS·e-paper 피드·KOReader 동기화 인증을 같은 IP에서 5분 안에 10번 틀리면 5분간 `429` | OPDS, e-paper feed and KOReader sync: 10 failed logins from one IP within 5 minutes get `429` for 5 minutes
- (security) `/opds` 받기가 카테고리 권한 없이 책 번호만으로 받아지던 문제: 웹과 같은 카테고리·다운로드 권한·열람 등급 검사, 받기 토큰은 발급받은 사용자의 권한으로 검사(OPDS-PSE 포함) | `/opds` downloads worked by book number regardless of category permission: now the same category, download and content-rating checks as the web, and download tokens use the issuing user's permissions (OPDS-PSE too)
- (security) 타치요미/미혼(`/app-opds`) 페이지·TXT·PDF 보기에 웹과 같은 열람 등급 검사 | Tachiyomi/Mihon (`/app-opds`) page, TXT and PDF views now check content rating like the web
- (security) 웹·`/app-opds` 만화 페이지 이미지를 공유 캐시(CDN·프록시)에 남기지 않음(`Cache-Control: private`) | Web and `/app-opds` comic page images are no longer stored in shared caches (CDN/proxy) (`Cache-Control: private`)
- (security) 휴지통 목록·복구·영구 삭제를 관리자가 아닌 로그인 사용자도 할 수 있던 문제 | Non-admin logged-in users could list, restore and permanently delete trashed books
- (security) API 오류 응답에 DB 계정·DB 이름 같은 서버 정보가 나가던 문제: 원문은 서버 로그에만 남기고, 잘못된 라이브러리 종류(`type`/`db_type`)는 `400` | API error responses leaked server details such as the DB user and database name: details now go to the server log only, and an invalid library type (`type`/`db_type`) gets `400`
- (security) 도서 목록 응답에 서버의 폴더 절대 경로가 들어가던 문제: 폴더 이름만 보냄 | Book list responses included the server's absolute folder path: only the folder name is sent now
- (security) 권한 화면의 사용자·카테고리 이름 이스케이프 | Escape user and category names in the permissions screen
- (docs) 플러그인 가이드: `db_type`은 4종만 허용(그 밖의 값은 오류), 사용자에게 보이는 오류 문구는 `ValueError`로 | Plugin guide: only the 4 `db_type` values are accepted (others raise), use `ValueError` for user-facing error text
- (change) 새 성인 도서 카테고리 번호를 9000부터 매김(일반 도서와 표지 폴더가 겹치지 않게, 기존 번호는 그대로) | New adult categories are numbered from 9000 so their cover folders don't overlap with general ones; existing numbers are kept

## v3.2.1
- (feat) e-paper 여러 기기 지원: 변환 프로필 6개(`v1`, `x4`, `x3`, `gray-low`, `gray-hd`, `color-hd`), 고해상도 등급은 그림을 회색·컬러 JPEG로 | e-paper multi-device: 6 conversion profiles (`v1`, `x4`, `x3`, `gray-low`, `gray-hd`, `color-hd`); high-res grades use gray/color JPEG images
- (feat) 내 설정에 "웹 받기 기기"·"피드 기기" 선택. 피드·표지·업로드는 피드 기기를 따르고, 설정하지 않으면 지금과 같은 `v1` | "Web download device" and "Feed device" in My settings; the feed, covers and uploads follow the feed device, unchanged `v1` when not set
- (feat) 책 메뉴 "기기용 받기": 웹 받기 기기에 맞춘 EPUB을 받음(Kindle은 Send to Kindle용). 다운로드 버튼은 그대로 원본 | Book menu "Download for device": an EPUB fitted to your web download device (Kindle via Send to Kindle); the download button still gives the original
- (feat) MCP 도구 `epaper_devices`, `set_epaper_device` | MCP tools `epaper_devices`, `set_epaper_device`
- (change) "기타 기기" 항목 이름에 예시 기기(크레마·리디페이퍼·Boox·교보 sam·루나 등) 표시 | "Other device" entries now name example devices (Crema, RIDIPAPER, Boox, Kyobo sam, Luna, etc.)
- (feat) 기기용 받기: 기기 폰트에서 □로 보일 글자 수·견본과 덜 빠지는 폰트를 안내 (BookOasis 펌웨어 기기, 실제 폰트 범위 기준) | Download for device: shows how many characters will appear as □ in the device font, with samples and fonts that miss fewer (BookOasis firmware devices, based on the real font range)
- (change) 펌웨어 기기 EPUB·TXT 변환에서 줄을 뒤집는 RLM류와 한자 이체자 선택자(IVS)를 지움 | Firmware-device EPUB and TXT conversion removes line-flipping RLM-type marks and CJK variation selectors (IVS)
- (change) TXT 변환은 기기와 상관없이 늘 `v1` 한 벌 | TXT conversion is always the single `v1` copy, whatever the device
- (change) MCP `epaper_cache_status`: `profile`·`books` 대신 `default_profile`, 프로필별 `profiles`, `epub_files`·`cover_files` | MCP `epaper_cache_status`: `default_profile`, per-profile `profiles`, `epub_files`/`cover_files` replace `profile`/`books`
- (docs) 기기 추가 기여 가이드 `docs/epaper-devices.md`, 명세 `docs/device-api.md`·OPDS 가이드(e-paper 피드, 기기 설정) 갱신 | contributor guide for devices `docs/epaper-devices.md`, updated spec `docs/device-api.md` and OPDS guide (e-paper feed, device settings)

## v3.2.0
- (feat) e-paper 리더 전용 OPDS 피드 `/opds-epaper/v1` — EPUB/TXT만, 40개씩 페이지 나눔, 받으면 기기에 맞춘 변환본(그림 2색 디더링, CSS·폰트 정리, TXT는 EPUB으로)을 보냄. 표준 `/opds`는 그대로 원본 | e-paper reader OPDS feed `/opds-epaper/v1` — EPUB/TXT only, 40 per page, downloads are device-optimized copies (2-color dithered images, trimmed CSS/fonts, TXT as EPUB); the standard `/opds` still serves originals
- (feat) KOReader 동기화: 같은 EPUB의 원본과 변환본 중 더 최근 위치를 서로 이어 받음 | KOReader sync: the original and the converted copy of the same EPUB now share the latest position
- (feat) 로컬 EPUB 업로드·변환 API와 기기 API 명세 `docs/device-api.md`, 캐시 관리 MCP 도구(`epaper_cache_status`, `clear_epaper_cache`) | local EPUB upload/convert API, device API spec `docs/device-api.md`, cache MCP tools (`epaper_cache_status`, `clear_epaper_cache`)

## v3.1.7
- (fix) OPDS 시리즈 이름에 `%` 뒤로 영문·숫자가 붙으면(예: `100%AB`) 시리즈를 열어도 책 목록이 비던 문제 수정 | fix OPDS series feeds coming up empty when the series name has `%` followed by letters or digits (e.g. `100%AB`)
- (fix) MariaDB DB 이름 접두사(`MARIADB_DATABASE_PREFIX`)를 바꾼 설치에서 시작 시 컬럼·인덱스 보강이 기본 이름(`media_*`) DB에 적용되던 문제 수정 | fix MariaDB installs with a custom `MARIADB_DATABASE_PREFIX` having startup column/index fixes applied to the default `media_*` databases instead

## v3.1.6
- (fix) TXT/EPUB 두 쪽 보기에서 화면 폭에 따라 왼쪽 쪽 글자가 넘길수록 조금씩 잘리던 문제 수정 | fix the left page's text getting cut off a little more with each page turn in TXT/EPUB two-page view on some screen widths

## v3.1.5
- (fix) TXT/EPUB 페이지 모드에서 글꼴이 적용된 뒤 문단이 겹쳐 보이던 문제 수정 | fix paragraphs appearing on top of each other in TXT/EPUB page mode after the font is applied


## v3.1.4
- (fix) 메타데이터 검색 결과에서 표지를 못 불러오면 대체 표지가 나오지 않던 문제 수정 | fix the fallback cover not showing when a metadata search result's cover fails to load
- (fix) 플러그인 위젯·검색 설명의 링크/강조가 닫히지 않아 뒤 내용까지 링크가 되던 문제 수정 | fix links/emphasis in plugin widgets and search descriptions never closing, turning the rest of the text into a link
- (fix) 휴지통 화면을 연 뒤 카테고리 삭제 등 다른 작업의 로딩 화면이 휴지통 안내로 바뀌던 문제 수정 | fix other tasks (e.g. deleting a category) showing the trash loading overlay after the trash tab was opened
- (fix) 설정 > 단축키의 기본값 표시가 실제 뷰어 동작과 다르던 문제 수정 | fix the shortcut settings showing default keys that differ from what the viewer actually uses
- (security) 알림 토스트와 플러그인 메뉴 이름이 HTML로 해석되던 문제 수정 — 이제 글자 그대로 표시 | toast messages and plugin menu labels are now shown as plain text instead of being parsed as HTML
- (improvement) 영상 강좌가 wmv·flv 파일도 인식(브라우저가 못 여는 형식은 기존처럼 자동 변환 재생), 오디오북 폴더 표지에 bmp·gif 허용 — 확장자 목록을 한 곳으로 통일 | video courses now pick up wmv and flv files (formats browsers can't open are transcoded as before), audiobook folder covers accept bmp and gif — extension lists unified in one place
- (fix) 스캔 중 DB가 잠겨 저장을 다시 시도할 때 그때까지의 기록이 조용히 사라질 수 있던 문제 수정 | fix scan writes that could be silently lost when saving was retried after a database lock
- (fix) 지연 스캔이 DB 저장 실패를 '표지 없음'으로 처리해 7일간 다시 시도하지 않던 문제, 영상 길이 채우기가 오류 한 번에 멈추던 문제 수정 | fix the lazy scan treating a failed DB save as 'no cover' (no retry for 7 days), and the video duration backfill stopping at the first error
- (fix) 앱 OPDS(Tachiyomi 등)의 읽기 진행률이 로그인한 사용자가 아니라 관리자 계정에 저장되던 문제 수정 — 이전 진행률은 관리자 계정에 남아 있음 | fix app OPDS (Tachiyomi etc.) reading progress being saved to the admin account instead of the signed-in user — earlier progress stays on the admin account
- (improvement) API 오류가 서버 로그에 `[API-ERROR]`로 남음(예전엔 대부분 기록 없이 사라짐), MariaDB 잠금 대기·데드락도 스캔 재시도 대상 | API errors are now logged as `[API-ERROR]` (most used to vanish without a trace); MariaDB lock waits and deadlocks now trigger a scan retry
- (refactor) MariaDB 스키마를 `services/schema_mariadb.py`로 옮겨 웹 서버가 CLI 도구를 불러오지 않게 함 | moved the MariaDB schema to `services/schema_mariadb.py` so the web server no longer imports a CLI tool
- (refactor) 쓰이지 않던 레거시 파서 `tools/scanner/parser.py` 제거 — 파서는 `tools/scanner/metadata/` 사용 | removed the unused legacy parser `tools/scanner/parser.py` — use `tools/scanner/metadata/`
- (refactor) 중복 코드 정리 — HTML 이스케이프·플러그인 메뉴·스캐너 DB 기록·표지 파일 이름 규칙 통합, 불필요한 CSS !important 49개와 쓰이지 않던 뷰어 여백 패널 제거 | code cleanup — shared HTML escaping, plugin menu rendering, scanner DB writer and cover file naming; removed 49 redundant CSS !important and an unused viewer margin panel

## v3.1.3
- (feat) 관리자 테이블 뷰 — 책 목록을 표로 보고(정렬·빈 값 필터·컬럼 선택) 셀에서 메타데이터를 바로 수정, CSV 내보내기 (일반/성인 도서, 넓은 화면) | admin table view — see the book list as a table (sort, empty-value filter, column picker), edit metadata in cells, export CSV (general/adult books, wide screens)
- (feat) MCP 도구 `list_series_table` 추가 | add the MCP tool `list_series_table`
- (fix) MCP `update_book_metadata`로 한 필드만 고쳐도 비어 있던 작가·출판사·줄거리에 화면용 문구('-' 등)가 저장되던 문제 수정 | fix MCP `update_book_metadata` writing display placeholders ('-' etc.) into empty author, publisher and summary when changing another field
- (improvement) 시리즈 상세 배경에 표지 대표 색 두 가지로 은은한 그라데이션 — 라이트 테마는 더 옅게, e-paper 테마와 무채색 표지는 적용 안 함 | series detail background gets a subtle two-tone gradient from the cover's main colors — lighter on the light theme, off on the e-paper theme and for colorless covers
- (fix) 시리즈 메타 수정(상세 화면·테이블 뷰·MCP)이 다른 카테고리의 같은 이름 시리즈까지 바꾸던 문제 수정 — 이제 그 카테고리만 바뀌고, 카테고리를 모르는데 이름이 여러 곳에 있으면 고치지 않음 | fix series metadata edits (series page, table view, MCP) also changing a same-named series in another category — now only that category changes, and an ambiguous name with no category is refused
- (improvement) 테이블 뷰에 수정 방법 안내 추가 — 셀을 고치면 잠기고 잠긴 시리즈엔 kavita.yaml이 반영되지 않음, 많은 양은 kavita.yaml + 스캔 권장. CSV는 확인용으로 표시 | table view now explains how to edit — editing locks the series and a locked series ignores kavita.yaml; use kavita.yaml + scan for bulk changes. CSV marked as review-only

## v3.1.2
- (fix) 볼 수 있는 카테고리가 하나도 없는 사용자에게 오디오북·영상 강좌 탭이 빈 채로 보이던 문제 수정 | fix the audiobook and video course tabs showing empty for users with no accessible category
- (fix) 카테고리 권한 확인 중 DB 오류가 나면 접근을 허용하던 문제 수정 — 이제 거부 | fix category permission checks allowing access when the DB check failed — now denied
- (improvement) 영상 강좌 폴더를 옮기거나 이름을 바꾸면 같은 강좌로 인식(이어 보기 기록 유지), 사라진 강좌는 목록에서 숨김 — 오디오북과 같은 규칙 | video courses keep their identity (and watch history) when their folder is moved or renamed, and vanished courses are hidden — same rules as audiobooks
- (improvement) 사용자 추가가 4개 DB에 같은 id로 저장되고, 중간에 실패하면 모두 되돌림 | adding a user now stores the same id in all four DBs and rolls back everywhere if one fails
- (fix) 대시보드 "읽는 중" 카드의 예비 열기 경로가 없는 함수를 불러 아무 일도 하지 않던 문제 수정 | fix the fallback open path of the dashboard "currently reading" card calling a missing function and doing nothing
- (feat) 독서메이트 샘플 플러그인 1.1.0 — 3D 캐릭터(VRM) 옵션 추가(기본 꺼짐, 기본 모델은 pixiv 공식 샘플), 책을 읽는 동안 마스코트 숨김 | Reading Mate sample plugin 1.1.0 — optional 3D character (VRM, off by default, pixiv's official sample model by default); the mascot hides while reading
## v3.1.1
- (fix) 관리자가 영상 강좌 접근을 꺼 둔 사용자에게도 영상 강좌 메뉴가 보이던 문제 수정 — 로그인 때 이 권한 값을 읽지 않고 늘 허용으로 처리했음 | fix the video course menu showing for users whose video access was turned off — the value was not read at sign-in and always treated as allowed
- (fix) 권한 관리의 오디오북·영상 강좌 탭에 메뉴 전체 허용 스위치 추가 — 이 값이 꺼져 있으면 카테고리 권한을 줘도 메뉴가 안 보이는데 화면에서 바꿀 방법이 없었음 | add a menu access switch to the audiobook and video course tabs of permission management — when it was off the menu stayed hidden despite category permissions, and there was no way to change it on screen
- (fix) 권한 관리의 사용자 권한 변경(성인·다운로드·콘텐츠 등급·오디오북)이 영상 DB에는 저장되지 않던 문제 수정 | fix user permission changes (adult, download, content rating, audiobook) not being saved to the video DB
