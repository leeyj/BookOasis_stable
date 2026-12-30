# 📖 BookOasis API Endpoints Specification (OpenAPI / Swagger Style)

이 문서는 BookOasis 미디어 서버 백엔드가 노출하는 API 엔드포인트의 입력 파라미터, 요청 바디(Request Body), 응답 스키마(Response JSON) 및 권한 요구사항을 Swagger/OpenAPI 스타일로 명세한 개발자 참조서입니다. 화면 내부에서만 쓰는 엔드포인트는 [15절](#15-문서에-넣지-않은-내부용-엔드포인트)에 이름만 적습니다.

---

## 🔐 전역 인증 및 공통 응답 규격

### 1. 인증 헤더 및 세션
* **Web API**: 쿠키 기반 Flask Session을 사용합니다. (`session['user_id']` 존재 여부 검사)
  * 개별 항목에 권한 표시가 없어도 `/api/*`는 전역 검사로 로그인이 필요합니다(없으면 401). 예외는 토큰으로 인증하는 `/api/webhook/*`와 공개 조회인 `/api/i18n/languages`, `/api/media/plugins/add-plugin-check`입니다.
  * 기본 비밀번호를 바꾸지 않은 세션은 `/api/*`가 403입니다(`is_default: true`).
* **OPDS API**: HTTP Basic Authentication (`Authorization: Basic <base64>`)을 준수합니다. 로그인 세션도 받습니다.
* **DB 스코프**: 값은 `general`(일반) / `adult`(성인) / `audiobook`(오디오북) / `video`(영상 강좌)입니다. 파라미터 이름은 API마다 `type` 또는 `db_type`이니 각 항목을 확인하십시오. 생략하면 대부분 `general`이고, **이름을 틀리면 오류 없이 `general`로 처리됩니다.**

### 2. 표준 에러 응답 규격 (JSON)
요청 처리 실패 시 HTTP 상태 코드와 함께 아래의 공통 JSON 객체를 반환합니다.
```json
{
  "success": false,
  "error": "에러 이유에 대한 다국어 설명문구"
}
```
스트리밍(`/api/media/stream`, `txt`, `epub*`, `pdf`), 컬렉션, 책갈피·주석, OPDS의 일부 오류는 `success` 없이 `{"error": "..."}`만 반환합니다. 성공 여부는 HTTP 상태 코드로 판단하십시오.

---

## 📂 1. 라이브러리 및 카테고리 관리 API (`media_admin` / `library_routes`)

### `[POST]` `/api/media/libraries/add`
* **설명**: 새로운 미디어 라이브러리 카테고리를 시스템에 등록하고 백그라운드 큐에 비동기 스캔 작업을 스케줄링합니다.
* **권한**: `@admin_required` (관리자 전용)
* **Content-Type**: `application/x-www-form-urlencoded`
* **요청 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `type` | string | 선택 | DB 스코프 (`general`/`adult`/`audiobook`/`video`, 기본값: `general`) |
  | `name` | string | 필수 | 카테고리 이름 (양끝 공백 제외 최대 25자, 고유값) |
  | `physical_path` | string | 필수 | 파일시스템 절대경로 (멀티경로 시 줄바꿈으로 구분) |
  | `is_remote` | string | 선택 | 원격 마운트 여부 (`1` / `0`) |
  | `rclone_rc_url` | string | 선택 | Rclone Remote Control 주소 (예: `http://localhost:5572`) |
  | `group_id` | integer | 선택 | 가상 상위 그룹 ID. 비우면 미분류로 저장 |
  | `content_kind` | string | 선택 | 카테고리 속성 코드(`manga`, `book` 등, 아래 "카테고리 속성 API" 참고). 생략하거나 비우면 `unspecified`(미지정). 목록에 없는 코드는 400 |
  | `hide_cover`, `hide_title` | string | 선택 | 표지 / 제목 숨김 (`1` / `0`, 기본 `0`) |
  | `cover_aspect_ratio` | string | 선택 | 표지 비율 (`4:3` / `16:9` / `1:1`, 기본 `4:3`) |
  | `icon`, `color` | string | 선택 | 사이드바 아이콘과 색 (기본 `fa-book`, `#94a3b8`) |
  | `gdrive_copy_remote`, `gdrive_view_local_mirror_path` | string | 선택 | 구글 드라이브 링크 카테고리용 설정(베타) |
  | `confirm_media_mismatch` | string | 선택 | `1`이면 아래 409 확인을 건너뜁니다 |

* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "message": "보관함이 생성되었으며 스캔이 대기열에 등록되었습니다."
  }
  ```
* **응답 (409)**: 경로의 파일 종류가 `type`과 맞지 않아 보이면 등록하지 않고 `{success: false, needs_confirmation: true, error, confirm_message, mismatch_kind}`를 반환합니다. 그대로 진행하려면 `confirm_media_mismatch=1`을 붙여 다시 보냅니다. `edit`도 같습니다.

---

### `[POST]` `/api/media/libraries/edit`
* **설명**: 기존 카테고리의 이름, 경로, 원격 연결 주소와 표시 옵션을 수정합니다. 재스캔은 **경로가 바뀐 때만** 대기열에 등록됩니다.
* **권한**: `@admin_required` (관리자 전용)
* **Content-Type**: `application/x-www-form-urlencoded`
* **요청 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `id` | integer | 필수 | 수정 대상 라이브러리 ID |
  | `type` | string | 선택 | DB 스코프 (`general`/`adult`/`audiobook`/`video`, 기본값: `general`) |
  | `name` | string | 필수 | 변경할 새 카테고리 명 |
  | `physical_path` | string | 필수 | 변경할 파일 시스템 절대 경로 |
  | `is_remote` | string | 선택 | 원격 연결 사용 플래그 |
  | `rclone_rc_url` | string | 선택 | Rclone 원격 API 서버 Endpoint 주소 |
  | `group_id` | integer | 선택 | 변경할 가상 상위 그룹 ID. 비우면 미분류로 이동 |
  | `content_kind` | string | 선택 | 변경할 카테고리 속성 코드. **필드를 보내지 않으면 기존 값을 유지**하고, 빈 문자열이면 미지정으로 바꿉니다 |
  | `hide_cover`, `hide_title` | string | 선택 | 표지 / 제목 숨김 (`1` / `0`, 기본 `0`) |
  | `cover_aspect_ratio` | string | 선택 | 표지 비율 (`4:3` / `16:9` / `1:1`, 기본 `4:3`) |
  | `icon`, `color` | string | 선택 | 사이드바 아이콘과 색 (기본 `fa-book`, `#94a3b8`) |
  | `gdrive_copy_remote`, `gdrive_view_local_mirror_path` | string | 선택 | 구글 드라이브 링크 카테고리용 설정(베타) |
  | `confirm_media_mismatch` | string | 선택 | `1`이면 아래 409 확인을 건너뜁니다 |

> ⚠️ `content_kind`를 뺀 선택 항목은 **보내지 않으면 기본값으로 덮어씁니다**(예: `group_id`를 빼면 미분류로 이동, `icon`을 빼면 `fa-book`). 이름만 바꿀 때도 `GET /api/media/libraries`의 현재 값을 함께 보내십시오.

---

### 카테고리 속성 API (`content_kind`)
카테고리를 만화·도서·잡지처럼 분류하는 값입니다. 코어는 값을 저장하고 노출하며(스캔 동작이 달라지는 `webtoon`·`music`은 아래 참고), 연관작품 검색 같은 분류 기준은 플러그인이 이 값을 읽어 사용합니다. 종류 목록은 세션(DB)마다 있고 관리자가 정의합니다.
* `POST /api/media/library-kinds/add`: `type`, `code`(영문 소문자로 시작하는 소문자·숫자·`-`·`_` 24자 이내, 생성 후 변경 불가), `name`(25자 이내, 고유)으로 종류 추가
* `POST /api/media/library-kinds/edit`: `type`, `code`, `name`으로 이름 변경
* `POST /api/media/library-kinds/delete`: `type`, `code`로 삭제. **기본 종류와 사용 중인 종류는 삭제할 수 없습니다**(사용 중이면 사용하는 카테고리 수를 알려 줍니다)
* **권한**: 모두 `@admin_required`
* **조회**: `GET /api/media/libraries` 응답의 `kinds`(`[{code, name, is_builtin, sort_order}]`)와 각 `libraries[].content_kind`(코드, 기본 `unspecified`)·`libraries[].content_kind_name`(표시 이름)을 사용합니다.
* **기본 종류**: 일반·성인 DB에는 `manga`(만화)·`novel`(소설)·`book`(도서)·`magazine`(잡지)·`webtoon`(웹툰), 오디오북 DB에는 `music`(음악)이 시딩됩니다(이름만 변경 가능). 영상 DB는 빈 목록으로 시작합니다. `webtoon`(회차가 폴더 대표 표지를 같이 씀)과 `music`(폴더를 앨범으로 봄)은 스캔 동작도 바꿉니다.

---

### `[POST]` `/api/media/libraries/delete`
* **설명**: 카테고리를 목록에서 바로 숨기고(`pending_delete`) 스캔 대기열에 `library_delete` 작업을 등록합니다. 하위 도서 메타데이터·독서 이력은 이 작업이 나눠 지우며, 응답은 `{success, queued: true, message}`입니다. 에러 보고서 파일은 요청 안에서 지웁니다.
* **권한**: `@admin_required`

### `[POST]` `/api/media/libraries/transfer`
* **설명**: 카테고리를 다른 보관함 DB(일반 ↔ 성인)로 도서·독서 이력과 함께 옮깁니다. form `id`, `from_type`, `to_type`. 요청은 원본을 숨기고 대상에 숨긴 카테고리를 만든 뒤 스캔 대기열에 `library_transfer` 작업을 등록하고 `{success, queued: true, message}`로 바로 응답합니다. 이관이 끝나면 대상 카테고리가 나타납니다. 스캔 중이거나 이 카테고리 도서의 TTS 음성을 만드는 중이면 400.
* **권한**: `@admin_required`

---

### 가상 상위 그룹 API
* `POST /api/media/library-groups/add`: `type`, `name`으로 그룹 생성
* `POST /api/media/library-groups/edit`: `type`, `id`, `name`으로 그룹 이름 변경
* `POST /api/media/library-groups/delete`: `type`, `id`로 그룹 삭제
* `POST /api/media/library-groups/move`: 그룹 순서 저장. JSON `{type, items}`
* `POST /api/media/plugin-groups/assign`: 카테고리 탭이 있는 플러그인을 그룹에 배정. JSON `{type, items}`
* `POST /api/media/libraries/move`: 카테고리의 그룹 소속과 그룹 내 순서를 일괄 저장
* **권한**: 모두 `@admin_required`
* **삭제 정책**: 그룹을 삭제해도 카테고리와 도서는 삭제되지 않으며 해당 카테고리는 미분류로 이동합니다.
* **조회**: `GET /api/media/libraries` 응답의 `groups`와 각 `libraries[].group_id`를 사용합니다. 일반 사용자에게는 접근 가능한 카테고리가 포함된 그룹만 반환합니다.
* **카테고리 이동 요청**: JSON 본문으로 `type`과 모든 카테고리의 `items`를 전달합니다. `items`는 화면 순서대로 `{"id": 12, "group_id": 3}` 형식을 사용하며 미분류는 `group_id: null`입니다.
* **정렬 정책**: 서버가 전달 순서를 그룹별 `sort_order`로 재계산해 단일 트랜잭션으로 저장합니다.

---

### `[GET]` `/api/media/libraries/schedules`
* **설명**: 전체 카테고리의 백그라운드 스캔 크론 스케줄 주기와 스캔 상태(Status) 목록을 가져옵니다.
* **권한**: `@admin_required`
* **쿼리 스트링**:
  * `type` (string, 선택): 조회 스코프 (4종, 기본값: `general`)
* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "libraries": [
      {
        "id": 1,
        "name": "일반 만화",
        "physical_path": "/data/comics",
        "cron_schedule": "0 3 * * *",
        "schedule_enabled": 1,
        "last_scanned_at": "2026-07-04 18:27:11",
        "scan_status": "ready",
        "is_remote": 0,
        "vfs_refresh_before_scan": 0,
        "rclone_rc_url": ""
      }
    ]
  }
  ```

---

## 🔑 2. 인증 및 사용자 계정 API (`auth`)

### `[POST]` `/login`
* **설명**: 사용자의 신원을 인증하여 세션을 생성합니다.
* **Content-Type**: `application/json` 또는 `application/x-www-form-urlencoded`
* **요청 바디 / 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `username` | string | 필수 | 로그인 계정 아이디 |
  | `password` | string | 필수 | 계정 비밀번호 |
  | `remember_me` | boolean | 선택 | 자동로그인 설정 여부. JSON은 `true`, form은 문자열 `on`만 인정 |

* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "role": "admin",
    "is_default_password": 0,
    "has_adult_access": 1,
    "has_audiobook_access": 1,
    "has_video_access": 1,
    "has_download_access": 1,
    "content_rating_max": 20
  }
  ```

---

### `[POST]` `/change-password`
* **설명**: 로그인된 세션의 사용자 비밀번호를 갱신합니다. 앞뒤 공백을 뺀 4자 이상, 256자 이하여야 합니다.
* **권한**: `@login_required`
* **요청 바디 (JSON)**:
  ```json
  {
    "new_password": "NewSecretPassword12!"
  }
  ```

---

## 📚 3. 도서 탐색 및 메타데이터 서비스 API (`media_library` / `library`)

### `[GET]` `/api/media/libraries`
* **설명**: 현재 로그인한 사용자가 접근할 수 있는 카테고리 목록과 가상 그룹, 속성 종류를 반환합니다. "전체보기"나 "즐겨찾기" 같은 화면용 항목은 들어 있지 않습니다.
* **쿼리 스트링**:
  * `type` (string, 선택): `general` / `adult` / `audiobook` / `video` (기본값: `general`)
* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "libraries": [
      {
        "id": 1, "name": "판타지 소설", "physical_path": "/data/novel",
        "series_count": 120, "book_count": 1830,
        "content_kind": "novel", "content_kind_name": "소설",
        "group_id": null, "sort_order": 0, "icon": "fa-book", "color": "#94a3b8",
        "hide_cover": 0, "hide_title": 0, "cover_aspect_ratio": "4:3",
        "is_remote": 0, "vfs_refresh_before_scan": 0, "rclone_rc_url": "",
        "gdrive_copy_remote": "", "gdrive_view_local_mirror_path": ""
      }
    ],
    "groups": [ { "id": 3, "name": "소설 모음" } ],
    "kinds": [
      { "code": "manga", "name": "만화", "is_builtin": 1, "sort_order": 1 },
      { "code": "novel", "name": "소설", "is_builtin": 1, "sort_order": 2 }
    ]
  }
  ```
* **관리자 전용 값**: `physical_path`, `rclone_rc_url`, `gdrive_copy_remote`, `gdrive_view_local_mirror_path`는 관리자에게만 실제 값을 줍니다. 일반 사용자에게는 빈 문자열(`""`)입니다(3.3.7부터).
* **비고**: DB가 잠시 잠겨 있으면 200과 함께 `{success: true, libraries: [], degraded: true, warning}`이 올 수 있습니다. 빈 목록을 "카테고리 없음"으로 처리하기 전에 `degraded`를 확인하십시오.

---

### `[GET]` `/api/media/list`
* **설명**: 보관함 내의 시리즈(도서 묶음) 리스트를 무한 스크롤 및 검색 조건에 맞게 페이지네이션하여 반환합니다.
* **비고**: 응답의 `is_favorite` 값은 로그인한 현재 사용자 기준으로 계산됩니다. (계정별 분리)
* **쿼리 스트링**:
  * `type` (string, 선택): `general` / `adult` / `audiobook` / `video` (기본값: `general`)
  * `library_id` (string, 선택): 카테고리 ID, `all`(전체), `favorite`(즐겨찾기)
  * `search` (string, 선택): 검색어
  * `page` (integer, 선택): 조회 페이지 번호 (기본: `1`)
  * `limit` (integer, 선택): 1회당 조회 개수 (기본: `30`)
  * `sort` (string, 선택, 기본 `asc`). 목록에 없는 값은 `asc`로 처리합니다.
    * `asc` / `desc`: 가나다순 (이름 앞의 `[태그]`는 빼고 비교)
    * `folder_asc` / `folder_desc`: 폴더 이름 그대로
    * `date_desc` / `date_asc`: 최신 / 과거 추가순
    * `count_desc` / `count_asc`: 권수 많은 / 적은 순
    * `score_desc`: 별점 높은 순
  * `genres`, `tags` (string, 선택): 쉼표로 구분한 필터. `filter_mode`(`and` / `or`, 기본 `and`)로 결합 방식을 정합니다.
  * `read_filter` (string, 선택): `exclude_read`(모든 권을 읽은 시리즈 제외) / `only_read`(그런 시리즈만)
  * `group_by` (`author`, 선택): 작가별 묶음 카드로 반환. `author_key`를 주면 그 작가의 시리즈만 반환합니다.
  * `include_has_metadata` (`1`, 선택): 응답의 `has_metadata`(시리즈에 실제 메타데이터가 있으면 `1`, 없으면 `0`)를 계산해서 채웁니다. 기본은 미계산(`null`)이며, 대형 카테고리에서는 수 초가 더 걸릴 수 있으니 필요한 경우에만 사용하세요.
* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "series": [
      {
        "series_name": "나 혼자만 레벨업",
        "library_id": 1,
        "series_alias": "",
        "display_name": "나 혼자만 레벨업",
        "representative_book_id": 198,
        "author": "추공",
        "genre": "판타지",
        "tags": "헌터물",
        "book_count": 8,
        "score": 90,
        "is_completed": 0,
        "is_favorite": 1,
        "metadata_locked": 0,
        "has_metadata": null,
        "content_rating_level": 0,
        "latest_added": "2026-06-01 12:00:00",
        "cover_image": "1/cover_l1.jpg?t=1710203948",
        "cover_align": "center"
      }
    ],
    "has_more": true
  }
  ```
* **표지 주소**: `cover_image`는 `1/cover_l1.jpg?t=…`처럼 상대경로로 올 수 있습니다. `http`나 `/api/`, `/covers/`로 시작하지 않으면 앞에 `/covers/`를 붙이십시오. 다른 API의 `cover_image`도 같습니다.

---

### `[GET]` `/api/media/detail`
* **설명**: 특정 시리즈의 메타 정보 및 속해 있는 단행본 권차 목록을 순서대로 조회합니다.
* **비고**: `books[].is_favorite` 값은 로그인한 현재 사용자 기준입니다. (계정별 분리)
* **쿼리 스트링**:
  * `type` (string, 선택): `general` / `adult` / `audiobook` / `video` (기본값: `general`)
  * `series` (string, 필수): 시리즈 명 (원본 `series_name` 또는 설정된 별칭 `series_alias` 수용 가능)
  * `library_id` (integer/string, 선택): 카테고리 ID (기본값: `all`). 같은 이름의 시리즈가 여러 카테고리에 있으면 지정하십시오.
  * `representative_book_id` (integer, 선택): 같은 이름의 작품 중 이 도서가 속한 것을 고릅니다. 목록 응답의 같은 이름 필드를 그대로 넘기면 됩니다.
* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "meta": {
      "series_name": "나 혼자만 레벨업",
      "series_alias": "나혼렙 별칭",
      "author": "추공",
      "isbn": "9791167771234",
      "publisher": "디앤씨미디어",
      "link": "https://...",
      "score": 5,
      "summary": "재능 없는 E급 헌터 성진우의 기적 같은 레벨업 대서사시.",
      "genre": "판타지, 액션",
      "tags": "헌터물, 성장물",
      "books_lv": "",
      "content_rating_level": 0,
      "content_rating_label": "전체이용가",
      "publication_status": "",
      "metadata_locked": 0,
      "has_metadata": 1,
      "banner_image": "",
      "cover_image": "/covers/1/cover_l1.jpg?t=1710203948"
    },
    "books": [
      {
        "id": 198,
        "title": "평범한 연애는 할 수 없어 01권 (리디)#198",
        "title_alias": "1권 별칭",
        "file_format": "imgdir",
        "total_pages": 192,
        "has_offsets": 1,
        "cover_image": "/covers/1/198.jpg?t=1710203948",
        "file_path": "/data/comics/평범한 연애는 할 수 없어/평범한 연애는 할 수 없어 01권 (리디)#198/__folder__.imgdir",
        "pages_read": 50,
        "is_completed": 0,
        "is_favorite": 0,
        "last_read_at": "2026-07-13 12:00:00"
      }
    ]
  }
  ```
* **오디오북·영상**: `books[]`에 트랙/에피소드가 들어 있고, `meta`에는 `id`, `total_duration`, `current_track_id` 또는 `current_episode_id`, `current_time`, `total_progress_pct`, `is_completed`가 있습니다. 음악 카테고리는 `is_music`이 참입니다.

### `[POST]` `/api/media/detail/edit`
* **설명**: 시리즈 메타정보를 수동으로 수정합니다. (관리자 전용)
* **권한**: `@admin_required`
* **Content-Type**: `application/x-www-form-urlencoded`
* **요청 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `type` | string | 선택 | DB 스코프 (`general` / `adult` / `audiobook`, 기본값: `general`) |
  | `series` | string | 필수 | 수정 대상 시리즈명 |
  | `library_id` | integer | 조건부 | 대상 카테고리. 같은 이름의 시리즈가 여러 카테고리에 있으면 필수(없으면 오류) |
  | `audiobook_id` | integer | 선택 | `type=audiobook`일 때 대상 오디오북 ID |
  | `series_alias` | string | 선택 | 시리즈 표시 별칭(Alias) |
  | `author` | string | 선택 | 저자 |
  | `isbn` | string | 선택 | ISBN |
  | `publisher` | string | 선택 | 출판사 |
  | `summary` | string | 선택 | 줄거리 |
  | `link` | string | 선택 | 외부 링크 |
  | `genre` | string | 선택 | 장르(쉼표 구분) |
  | `tags` | string | 선택 | 태그(쉼표 구분) |
  | `books_lv` | string | 선택 | 도서 등급 (`everyone`/`ma15+`/`m`/`r18`/`adult only`/`adult only 18+`/`일반`/`15세`/`18세`/`성인망가`/`포르노` 중 하나, 미지정 시 전체이용가) |
  | `cover_image` | file | 선택 | 표지 이미지 파일 |

### `[POST]` `/api/media/lock-metadata`
* **설명**: 시리즈(또는 낱권) 메타데이터를 잠급니다(`metadata_locked = 1`). 잠긴 도서는 다음 스캔이 메타데이터를 덮어쓰지 않습니다. 관리자 테이블 뷰의 자물쇠 토글이 사용합니다. (관리자 전용, 일반/성인 도서만)
* **권한**: `@admin_required`
* **Content-Type**: `multipart/form-data` 또는 `application/x-www-form-urlencoded`
* **요청 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `type` | string | 선택 | DB 스코프 (`general` 또는 `adult`, 기본값: `general`) |
  | `series_name` | string | 조건부 | 대상 시리즈명. 있으면 그 시리즈의 모든 권을 잠급니다 |
  | `library_id` | int | 선택 | `series_name`과 함께 주면 그 카테고리로 범위를 좁힙니다 |
  | `book_id` | int | 조건부 | `series_name`이 없을 때 대상 도서 ID |
* **응답**: 성공 시 `{"success": true}`, 대상이 없으면 404.

### `[POST]` `/api/media/unlock-metadata`
* **설명**: 메타데이터 잠금을 해제합니다(`metadata_locked = 0`). 파라미터는 `lock-metadata`와 같습니다. 오디오북(`type=audiobook`)은 `book_id`로만 해제합니다.
* **권한**: `@admin_required` (3.3.7부터. 이전에는 로그인만 확인)
* **응답**: 성공 시 `{"success": true, "message": ...}`, 대상이 없거나 이미 해제되었으면 404.

### `[POST/PATCH]` `/api/media/series/alias`
* **설명**: 특정 시리즈 전용 표시 별칭(`series_alias`)을 수정/삭제합니다. (관리자 전용)
* **권한**: `@admin_required`
* **Content-Type**: `application/json` 또는 `application/x-www-form-urlencoded`
* **요청 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `type` | string | 선택 | DB 스코프 (기본값: `general`) |
  | `series` | string | 필수 | 원본 시리즈명 (`series_name`) |
  | `series_alias` | string | 선택 | 설정할 표시 별칭 (빈 값이면 기본 폴더명으로 원복) |

### `[POST/PATCH]` `/api/media/books/{book_id}/alias`
* **설명**: 단일 권수/도서 전용 표시 별칭(`title_alias`)을 수정/삭제합니다. (관리자 전용)
* **권한**: `@admin_required`
* **Content-Type**: `application/json` 또는 `application/x-www-form-urlencoded`
* **요청 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `type` | string | 선택 | DB 스코프 (기본값: `general`) |
  | `title_alias` | string | 선택 | 설정할 도서 표시 별칭 (빈 값이면 원본 제목으로 원복) |

### `[POST]` `/api/media/books/{book_id}/apply-metadata`
* **설명**: 메타데이터 검색(플러그인) 결과를 선택해 단일 도서에 적용합니다. (관리자 전용)
* **권한**: `@admin_required`
* **Content-Type**: `application/json` 또는 `application/x-www-form-urlencoded`
* **요청 바디(JSON) 예시**:
  ```json
  {
    "type": "general",
    "source": "naver_book",
    "item_data": {
      "title": "도서명",
      "author": "저자",
      "isbn": "9791167771234",
      "publisher": "출판사",
      "description": "설명",
      "link": "https://..."
    }
  }
  ```
* **비고**: `item_data.isbn`이 제공되면 플러그인 apply 로직에서 `books.isbn`까지 함께 반영됩니다.

### `[POST]` `/api/media/meta/copy`
* **설명**: 추천 메타정보를 동일 시리즈에 일괄 복사합니다. (관리자 전용)
* **권한**: `@admin_required`
* **Content-Type**: `application/x-www-form-urlencoded`
* **요청 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `type` | string | 필수 | DB 스코프 (`general` 또는 `adult`) |
  | `target_series` | string | 필수 | 대상 시리즈명 |
  | `target_library_id` | integer | 필수 | 대상 라이브러리 ID |
  | `source_book_id` | integer | 필수 | 원본 메타를 가져올 도서 ID |
* **비고**: 복사 항목에 `isbn`이 포함됩니다.

---

### `[POST|PATCH]` `/api/media/books/{book_id}/favorite`
* **설명**: 단일 도서의 즐겨찾기 상태를 변경합니다.
* **권한**: 로그인 사용자
* **Content-Type**: `application/x-www-form-urlencoded`
* **요청 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `type` | string | 필수 | DB 스코프 (`general` 또는 `adult`) |
  | `is_favorite` | integer | 필수 | `1`: 즐겨찾기 추가, `0`: 즐겨찾기 해제 |
* **비고**: 즐겨찾기 저장은 계정별(`user_id`)로 분리되며, 다른 사용자 계정에는 영향이 없습니다.

### `[POST|PATCH]` `/api/media/series/favorite`
* **설명**: 특정 시리즈 전체 도서를 즐겨찾기/해제 처리합니다.
* **권한**: 로그인 사용자
* **Content-Type**: `application/x-www-form-urlencoded`
* **요청 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `type` | string | 필수 | DB 스코프 (`general` 또는 `adult`) |
  | `series_name` | string | 필수 | 대상 시리즈명 |
  | `is_favorite` | integer | 필수 | `1`: 즐겨찾기 추가, `0`: 즐겨찾기 해제 |
  | `library_id` | integer | 선택 | 카테고리 ID. 주면 그 카테고리의 시리즈만 바꿉니다. 빼면 모든 카테고리의 같은 이름 시리즈가 함께 바뀝니다(일반·성인 도서만 해당) |
* **비고**: 처리 결과는 현재 로그인한 사용자 계정에만 적용됩니다.

---

## ⚡ 4. 실시간 미디어 스트리밍 및 진행률 API (`media_stream` / `stream`)

### `[GET]` `/api/media/stream`
* **설명**: 압축 해제 없이 ZIP/CBZ 압축 파일 내 특정 페이지 파일을 실시간으로 추출 및 트랜스코딩 서빙합니다.
* **쿼리 스트링**:
  * `book_id` (integer, 필수): 도서 고유 번호
  * `page_idx` (integer, 선택): 0부터 세는 페이지 번호 (기본: `0`)
  * `db_type` (string, 선택): DB 스코프 (`general` / `adult`, 기본값: `general`)
* **헤더 응답**: `Content-Type: image/webp` 또는 `image/jpeg` (동적 이미지 바이너리)

---

### `[POST]` `/api/media/progress`
* **설명**: 사용자의 독서 페이지 진행 현황을 실시간으로 추적/기록하여 메인 뷰어 재진입 시 복원할 수 있도록 저장합니다.
* **요청 바디 (JSON)**:
  ```json
  {
    "db_type": "general",
    "book_id": 105,
    "page_idx": 7,
    "total_pages": 32,
    "epub_session": {"cfi": "...", "href": "...", "index": 3, "percent": 42, "fingerprint": "..."},
    "flush_immediately": false
  }
  ```
* **필수**: `book_id`, `page_idx`(0부터). `epub_session`은 EPUB만 보냅니다.
* **비고**: 보통은 버퍼에 모았다가 저장합니다. `flush_immediately: true`는 바로 DB에 쓰고, DB가 바빠 저장하지 못하면 503을 반환합니다. 저장된 위치는 `GET /api/media/progress-state`(13절)로 읽습니다.

---

### `[GET]` `/api/media/epub`
* **설명**: EPUB 압축 파일 내부의 챕터(XHTML/HTML) 목록을 정제하여 순차적인 JSON 배열 형태로 가져옵니다. (내부 삽화 이미지 태그 주소 치환 완료)
* **쿼리 스트링**:
  * `book_id` (integer, 필수): 도서 고유 번호
  * `db_type` (string, 선택): DB 종류 스코프 (`general` / `adult`, 기본값: `general`)
* **응답 예시 (200 OK)**:
  ```json
  {
    "title": "책 제목",
    "chapters": [
      {
        "title": "표지",
        "content": "<div class=\"epub-content\">...</div>"
      }
    ],
    "toc": []
  }
  ```
* **비고**: 응답에 `success` 키가 없습니다. 모든 챕터를 한 번에 풀어 응답이 크므로 새로 만드는 뷰어는 11절의 `epub/meta` + `epub/chapter`를 쓰십시오.

---

## 📱 5. OPDS 및 모바일 외부 앱 연동 API (OPDS)

OPDS API는 HTTP Basic Authentication (`Authorization: Basic <base64>`) 또는 로그인 세션으로 인증합니다. 예외는 두 가지입니다: 검색어 없는 `/opds/search`·`/opds-adult/search`(OpenSearch 설명)는 인증이 없고, `/opds/download`와 `/opds/pse`는 피드가 링크에 붙인 서명 토큰(`?token=`)도 받습니다. 성인 피드는 관리자만 쓸 수 있습니다.

e-paper 기기용 피드(`/opds-epaper/v1`)는 [device-api.md](./device-api.md)에 따로 적습니다.

### `[GET]` `/opds`
* **설명**: 일반 도서 전용 OPDS 카탈로그의 네비게이션 최상위 피드(Atom XML)를 가져옵니다.

### `[GET]` `/opds-adult`
* **설명**: 성인 도서 전용 OPDS 카탈로그의 네비게이션 최상위 피드(Atom XML)를 가져옵니다. (관리자 권한 필수)

### `[GET]` `/opds/search`
* **설명**: 일반 OPDS 피드 내의 책 검색을 지원합니다.
* **쿼리 스트링**:
  * `q` 또는 `query` (string, 선택): 검색할 책 제목, 시리즈명, 저자 키워드.
* **응답 규격**:
  * 키워드(`q`)가 비어 있을 경우: OpenSearch Description XML 문서 (`application/opensearchdescription+xml`)
  * 키워드(`q`)가 존재할 경우: 검색 결과 매칭 도서 목록 Atom XML 피드 (`application/atom+xml`)

### 하위 피드와 파일 받기
성인은 같은 경로의 `/opds/adult/…`(별칭 `/opds-adult/…`)를 씁니다. 앱은 주소를 만들지 말고 피드의 링크를 따라가십시오.
* `[GET]` `/opds/library/<lib_id>` — 카테고리의 시리즈
* `[GET]` `/opds/series/<lib_id>/<series_name>` — 시리즈의 권
* `[GET]` `/opds/recently-added`, `/opds/recently-read` — 신규 추가, 최근 읽은 도서
* `[GET]` `/opds/download/<db_type>/<book_id>` — 원본 파일. 카테고리 권한이 없으면 404, 다운로드 권한이 없거나 열람 등급을 넘으면 403. `.zip`은 `.cbz` 이름으로 내려갑니다.

### `[GET]` `/opds/pse/<db_type>/<book_id>/<page>`
* **설명**: OPDS-PSE 페이지 스트리밍. 만화 한 페이지 이미지(`page`는 0부터). 피드의 `http://vaemendis.net/opds-pse/stream` 링크(`pse:count` = 페이지 수)가 가리킨다. 페이지 수를 아는 ZIP/CBZ/이미지 폴더 도서에만 링크가 붙는다.
* **인증**: Basic Auth, 또는 피드가 링크에 붙여 준 서명 토큰(`?token=`, 1시간). 본 페이지는 그 사용자의 읽은 위치로 기록된다.

### KOReader 진행 동기화 (kosync 호환)
KOReader "진행 상황 동기화"의 사용자 지정 서버 주소는 `/kosync`. 인증은 헤더 `x-auth-user`(BookOasis 사용자명), `x-auth-key`(계정 메뉴에서 정한 **동기화 비밀번호**의 MD5).
* `[GET]` `/kosync/users/auth` → `{"authorized": "OK"}` / 401
* `[PUT]` `/kosync/syncs/progress` — 본문 `{document, progress, percentage, device, device_id}` → `{document, timestamp}`. 문서가 OPDS로 내려받은 페이지 기반 도서(만화/PDF)면 BookOasis 읽은 위치에도 반영
* `[GET]` `/kosync/syncs/progress/<document>` → 마지막 위치(없으면 `{}`). 페이지 기반 도서는 웹에서 더 나중에 읽었으면 웹 위치(device `BookOasis`)
* `[POST]` `/kosync/users/create` → 402 (가입 대신 BookOasis 계정 사용)
* `document`: KOReader 기본(바이너리) 방식의 partial MD5. `/opds/download`가 내려줄 때 서버가 같은 값을 계산해 도서와 이어 둔다.
* 웹(로그인 세션): `[GET|POST|DELETE]` `/api/kosync/settings` — 동기화 비밀번호 상태/설정(`{"password"}`, 4자 이상)/해제

---

### `[GET]` `/app-opds` / `/app-opds-adult`
* **설명**: 타치요미/미혼(Tachiyomi/Mihon) 등 비표준 OPDS 클라이언트를 위한 전용 엔드포인트입니다. 내부 성능 캐시를 탑재하고 있습니다.

### `[GET]` `/app-opds/search` / `/app-opds-adult/search`
* **현재 꺼져 있습니다.** 어떤 요청이든 503과 `{"success": false, "error": "App-OPDS search is temporarily disabled"}`를 반환합니다. 검색은 아래 `/app-opds/api/media/list?search=` 또는 `/opds/search`를 쓰십시오.

### `[GET]` `/app-opds/download/<db_type>/<book_id>`
* **설명**: 원본 파일을 내려받습니다. 권한 규칙과 상태 코드는 `/opds/download`와 같습니다(3.3.4부터).

### `/app-opds/api/media/*` (앱용 JSON API)
웹 API와 같은 응답을 Basic Auth로 받는 경로입니다. 성인은 `/app-opds-adult/api/media/*`를 씁니다(관리자만).
* `[GET]` `list`, `all-list`, `libraries`, `detail`, `books/<book_id>/info` — 쿼리는 웹 API와 같고 DB 스코프는 `type`. `list`는 `library_id`, `search`, `sort`, `page`, `limit`만 받고, `libraries`에는 `groups`·`kinds`가 없습니다.
* `[GET]` `stream`(`book_id`, `page_idx`), `txt`(`book_id`), `pdf`(`book_id`, Range 지원) — DB 스코프는 `db_type`. 카테고리 권한과 열람 등급을 검사합니다.
* `[GET]` `progress-state`, `[POST]` `progress`, `unread`, `preload-next-book` — DB 스코프는 `db_type`. `unread`는 `book_id` 한 권만 처리합니다.
* 그 밖: `[GET|POST]` `/app-opds/login`(인증 확인), `[GET]` `/app-opds/covers/<path>`(`/covers/`로 이동), 하위 피드 `/app-opds/library/<lib_id>`, `/app-opds/series/<lib_id>/<series_name>`, `/app-opds/recently-added`, `/app-opds/recently-read` (성인은 `/app-opds/adult/…`)

### `[GET]` `/opds/favorite` / `/opds/adult/favorite` / `/opds-adult/favorite` / `/app-opds/favorite` / `/app-opds/adult/favorite`
* **설명**: 즐겨찾기 전용 피드(Atom XML)를 반환합니다.
* **비고**: 인증된 사용자 계정 기준의 즐겨찾기만 반환합니다. (계정별 분리)

---

## 📡 6. 외부 연동 및 자동화용 웹훅 API (Webhook)

### `[GET]` 또는 `[POST]` `/api/webhook/scan`
* **설명**: 외부 마운트 제어(gd-poller 등)나 자동화 갱신 트리거 시, 세션 로그인 없이 쿼리 스트링이나 form의 보안 토큰만으로 라이브러리 스캔 작업을 즉시 대기열에 비동기 등록합니다. `path`를 함께 지정하면 라이브러리 전체가 아닌 해당 폴더(시리즈) 하나만 즉시 동기 스캔+등록합니다.
* **권한**: 비세션 인증 (`WEBHOOK_TOKEN`과 일치해야 함). 토큰 값은 DB 설정 `WEBHOOK_TOKEN`이 우선이고, 비어 있으면 `.env` 값을 씁니다.
* **주의**: 이 API는 `X-Webhook-Token` 헤더를 읽지 않습니다. 헤더는 아래 두 조회 API에서만 됩니다.
* **요청 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `token` | string | 필수 | `WEBHOOK_TOKEN` 값 |
  | `library_id` | integer | 필수 | 동기화 스캔을 수행할 대상 라이브러리 카테고리의 고유 ID |
  | `type` | string | 선택 | 라이브러리 데이터베이스 영역 (`general`/`adult`/`audiobook`/`video`, 기본값: `general`) |
  | `force` | string | 선택 | `1` / `true` / `on`이면 강제 스캔 |
  | `path` | string | 선택 | 라이브러리 물리 경로 기준 상대경로. 지정 시 전체 스캔 대신 해당 폴더 하나만 즉시 동기 스캔 |

* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "already_queued": false,
    "message": "\"만화_완결A (general)\" 스캔 작업이 대기열에 성공적으로 등록되었습니다."
  }
  ```
  이미 실행 중이거나 대기 중이면 새로 넣지 않고 `already_queued: true`로 200을 반환합니다. `path`를 지정한 호출의 응답에는 `already_queued`가 없습니다.
* **응답 예시 (401 Unauthorized - 토큰 오류)**:
  ```json
  {
    "success": false,
    "error": "Invalid webhook token."
  }
  ```

### `[GET]` `/api/webhook/plugins/status`
* **설명**: 외부 모니터링 프로그램(알림 봇, 헬스체크 스크립트 등)이 세션 로그인 없이 플러그인 로드 성공/실패 현황을 조회할 수 있는 read-only 웹훅 API. 관리자 대시보드 상단의 플러그인 상태 패널과 동일한 데이터를 반환합니다. `/api/webhook/scan`과 동일한 `WEBHOOK_TOKEN`을 공유하므로 별도 키 발급이 필요 없습니다.
* **권한**: 비세션 인증 (`WEBHOOK_TOKEN`을 쿼리스트링 `token` 또는 `X-Webhook-Token` 헤더로 전달)
* **요청 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `token` | string | 조건부 필수 | `WEBHOOK_TOKEN` 값. `X-Webhook-Token` 헤더로 대신 전달해도 됨(둘 중 하나만 있으면 됨) |

* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "error_count": 1,
    "statuses": [
      {"plugin_id": "naver_book", "status": "success", "message": null, "occurred_at": "2026-08-13 05:27:49"},
      {"plugin_id": "stats_dashboard", "status": "error", "message": "No module named 'foo'", "occurred_at": "2026-08-13 05:27:49"}
    ],
    "recent_events": [ "... 최근 상태 변화 이력 최대 50건 (statuses와 동일한 필드 구조) ..." ]
  }
  ```
* **응답 예시 (401 Unauthorized - 토큰 오류)**: `/api/webhook/scan`과 동일한 형식.
* **참고**: `statuses`는 플러그인별 가장 최근 상태 1건씩(현재 상태 스냅샷), `recent_events`는 상태가 실제로 바뀐 시점들의 이력(성공→실패, 실패→성공 전환 시마다 1건 기록, 상태 불변 시에는 기록 안 함)입니다.

### `[GET]` `/api/webhook/system/db-engine`
* **설명**: DB 게이트웨이(API)를 거치지 않고 DB에 직접 접속해야 하는 외부 연동 프로그램/플러그인이, 현재 운영 중인 DB 엔진이 SQLite인지 MariaDB인지 사전에 확인할 수 있는 read-only 웹훅 API. `DB_ENGINE`(또는 `DBMS`) 환경변수 판별 로직을 그대로 반영합니다.
* **권한**: 비세션 인증 (`WEBHOOK_TOKEN`을 쿼리스트링 `token` 또는 `X-Webhook-Token` 헤더로 전달)
* **요청 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `token` | string | 조건부 필수 | `WEBHOOK_TOKEN` 값. `X-Webhook-Token` 헤더로 대신 전달해도 됨(둘 중 하나만 있으면 됨) |

* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "engine": "sqlite",
    "is_mariadb": false
  }
  ```
* **응답 예시 (401 Unauthorized - 토큰 오류)**: `/api/webhook/scan`과 동일한 형식.
* **참고**: `engine`은 `"sqlite"` 또는 `"mariadb"` 둘 중 하나이며(환경변수가 `mysql`이어도 `mariadb`로 정규화), `is_mariadb`는 동일 정보를 boolean으로 제공합니다.

#### 💡 외부 폴러(gd-poller 등) 연동 설정 예시 (YAML)

외부 Google Drive 변경 모니터링 도구인 [`gd-poller`](https://github.com/halfaider/gd-poller)와 연동하면, 스케줄러의 전체 디렉토리 스캔을 기다리지 않고 변경이 감지된 폴더(시리즈) 하나만 즉시 스캔+등록할 수 있습니다.

`gd-poller`에는 범용 HTTP 웹훅 디스패처가 없고, `CommandDispatcher`는 설정한 명령어 뒤에 `[action, file|directory, path, removed_path?]`를 그대로 인자로 append해서 실행하는 구조라 `curl`을 직접 command로 지정할 수 없습니다(경로가 쿼리스트링이 아닌 위치 인자로 붙습니다). 이를 위해 인자를 받아 라이브러리 상대경로로 변환한 뒤 `/api/webhook/scan`을 호출하는 브릿지 스크립트를 `tools/gdpoller_scan_bridge.py`에 포함해두었습니다.

**CommandDispatcher 설정 (gd-poller config.yaml)**
```yaml
- class: CommandDispatcher
  command: >-
    python3 /path/to/media_server/tools/gdpoller_scan_bridge.py
    --base-url http://your-bookoasis-ip:5930
    --token oasis_secure_api_token_1234
    --library-id 25
    --type general
    --root /path/that/gd-poller/sees/as/the/library/root
    --debounce 20
```

* `--root`는 gd-poller가 인식하는(= mappings 적용 후) 라이브러리 물리 경로의 루트입니다. 브릿지 스크립트가 변경된 파일의 부모 폴더를 이 루트 기준 상대경로로 변환해 `path` 파라미터로 넘깁니다.
* `--debounce`(초)는 동일 폴더에 대한 연속 이벤트를 로컬에서 걸러내는 값입니다. gd-poller의 `CommandDispatcher` 자체는 폴더 단위 버퍼링/그룹핑을 하지 않으므로(파일 단위로 즉시 dispatch), 다중 파일이 한꺼번에 올라오는 경우를 대비해 스크립트 쪽에서 최소한의 중복 호출 억제를 수행합니다.

### 아웃바운드 표준 이벤트 웹훅 (Outbound Standard Event Webhook)

BookOasis는 외부 수신 서버로 도서 이벤트를 `POST` 전송할 수 있습니다.

- 대상 URL 설정:
  - `WEBHOOK_EVENT_ENDPOINT` (단일)
  - `WEBHOOK_EVENT_ENDPOINTS` (다중, 쉼표/개행/세미콜론 구분). 값이 있으면 `WEBHOOK_EVENT_ENDPOINT`보다 우선
- 관련 설정:
  - `WEBHOOK_EVENT_TIMEOUT` (초, 기본 5)
  - `WEBHOOK_EVENT_RETRY` (재시도 횟수, 기본 2, 최대 5)
  - `WEBHOOK_EVENT_SECRET` (설정 시 `X-BookOasis-Signature` HMAC-SHA256 헤더 포함)

* **발행 이벤트 타입**:
  - `book.new` : 신규 도서 감지 시
  - `book.read` : 독서 진행도 증가 시
  - `book.finish` : 완독 전이(미완료 -> 완료) 시
  - `tts.ready` : 듣기 음성 미리 만들기 완료 시. `Metadata` 필드가 아래 표와 다르므로 [guide_plugins.md](./guide_plugins.md)의 `tts.ready` 항목을 보십시오

* **요청 메서드**: `POST`
* **Content-Type**: `application/json`
* **요청 바디 예시**:
  ```json
  {
    "event": "book.read",
    "user": true,
    "Account": {
      "id": 123456,
      "title": "사용자이름"
    },
    "Metadata": {
      "type": "book",
      "format": "epub",
      "title": "책 제목",
      "author": "저자 이름",
      "publisher": "출판사",
      "series": "시리즈 명",
      "seriesIndex": null,
      "progress": 45,
      "totalPages": null,
      "currentLocation": "epubcfi(/6/2[chap01]!/4/2/14)",
      "addedAt": 1690000000
    }
  }
  ```

* **포맷별 제약사항**:
  - EPUB/TXT는 물리 페이지가 고정되지 않아 `totalPages`가 `null`일 수 있습니다.
  - 진행도 해석은 `Metadata.progress`(0~100)를 우선 사용하십시오.
  - `Metadata.currentLocation`은 포맷별 포인터로 해석하십시오.
    - EPUB: `href`/`cfi`/`spine` 문자열
    - TXT: `chunk:N`
    - PDF/ZIP/CBZ: `page:N`

* **헤더 예시 (서명 사용 시)**:
  - `X-BookOasis-Event: book.read`
  - `X-BookOasis-Signature: sha256=<hexdigest>`

#### 이벤트 필드 보장/Nullable 규격표

`book.*` 이벤트 기준입니다.

| 필드 경로 | 타입 | 보장 여부 | Nullable | 비고 |
| :--- | :--- | :--- | :--- | :--- |
| `event` | string | 항상 포함 | 아니오 | `book.new`, `book.read`, `book.finish` |
| `user` | boolean | 항상 포함 | 아니오 | 시스템 이벤트는 `false` 가능 |
| `Account.id` | integer | 항상 포함 | 아니오 | 시스템 이벤트는 `0` |
| `Account.title` | string | 항상 포함 | 아니오 | 시스템 이벤트는 `system` |
| `Metadata.type` | string | 항상 포함 | 아니오 | 현재 `book` |
| `Metadata.format` | string | 항상 포함 | 예 | 미확인 포맷은 빈 문자열 가능 |
| `Metadata.title` | string | 항상 포함 | 예 | 원본 메타 누락 시 빈 문자열 |
| `Metadata.author` | string | 항상 포함 | 예 | 원본 메타 누락 시 빈 문자열 |
| `Metadata.publisher` | string | 항상 포함 | 예 | 원본 메타 누락 시 빈 문자열 |
| `Metadata.series` | string | 항상 포함 | 예 | 시리즈 미매핑 시 `null` |
| `Metadata.seriesIndex` | integer | 항상 포함 | 예 | 현재 기본 `null` |
| `Metadata.progress` | integer | 항상 포함 | 아니오 | 0~100 정수 |
| `Metadata.totalPages` | integer | 항상 포함 | 예 | EPUB/TXT에서 `null` 가능 |
| `Metadata.currentLocation` | string | 항상 포함 | 예 | 포맷별 포인터(`epubcfi`, `chunk:N`, `page:N`) |
| `Metadata.addedAt` | integer | 항상 포함 | 예 | Unix timestamp seconds |

#### 이벤트별 권장 소비 규칙

- `book.new`: 신규 인덱싱 이벤트로 간주, 진행률 필드는 참고용
- `book.read`: 진행률 갱신 이벤트로 간주, `progress`를 1차 소스로 사용
- `book.finish`: 완독 확정 이벤트로 간주, 동일 도서/사용자 중복 처리(멱등) 권장

---

## 💻 7. 프론트엔드 연동용 전역 JavaScript API (Frontend JS API)

플러그인이나 커스텀 스크립트 등 프론트엔드 환경에서 특정 도서를 클릭했을 때 상세 뷰어 화면으로 페이지 전환을 유발하려는 경우, 아래의 전역 함수를 호출할 수 있습니다.

### `window.openBookDetail(event, seriesName, libraryId, representativeBookId, displayTitle)`
* **설명**: 메인 대시보드 또는 그리드 화면을 숨기고 지정한 시리즈의 상세 단행본 목록 화면(`detail` view)을 활성화하여 렌더링합니다.
* **파라미터**:
  * `event` (Object, 선택/nullable): 마우스 클릭 이벤트 객체 (필요하지 않은 경우 `null` 입력)
  * `seriesName` (string, 필수): 이동하려는 시리즈명
  * `libraryId` (integer/string, 선택/nullable): 해당 시리즈가 소속된 라이브러리 카테고리 ID
    * *Tip*: `libraryId`를 모르는 경우 `null` 또는 `'all'`을 전달하면, 백엔드 서비스가 DB에서 해당 시리즈의 실제 소속 라이브러리를 역추적하여 매핑해주므로 안전하게 호출이 가능합니다.
  * `representativeBookId` (integer, 선택): 같은 이름의 작품이 여럿일 때 대상을 고를 대표 도서 ID
  * `displayTitle` (string, 선택): 상세 화면에 표시할 제목
* **호출 예시**:
  ```javascript
  // 시리즈 상세화면 강제 이동 (라이브러리 자동 매핑)
  window.openBookDetail(null, '평범한 연애는 할 수 없어');
  ```

### `window.openReader(bookId, format, title, pagesRead, totalPages)`
* **설명**: 지정된 도서 ID의 뷰어(책 읽기 화면) 모달을 즉시 실행하여 띄웁니다.
* **파라미터**:
  * `bookId` (integer, 필수): 대상 도서의 고유 ID (`books.id`)
  * `format` (string, 필수): 파일 포맷 (`'zip'`, `'cbz'`, `'epub'`, `'pdf'`, `'txt'`, `'imgdir'`)
  * `title` (string, 필수): 뷰어 상단에 표기될 도서명
  * `pagesRead` (integer, 선택): 기존 페이지 독서 진행도 (기본: `0`)
  * `totalPages` (integer, 선택): 도서의 총 페이지 수 (기본: `0`)
* **호출 예시**:
  ```javascript
  // 단일 도서 뷰어 즉시 열기
  window.openReader(198, 'imgdir', '평범한 연애는 할 수 없어 01권', 0, 192);
  ```

### 상세 딥링크 URL 규격 및 주소 복원 정책
* **목적**: 상세 화면 재진입(새로고침/뒤로가기/외부 공유 링크)을 안정적으로 지원하기 위한 프론트엔드 라우팅 규격입니다.
* **표준 딥링크 포맷**:
  * `/#detail?v=<URL-safe-Base64-token>`
  * `v` 토큰 payload에는 `series`, `libraryId`, `repBookId`, `displayTitle` 정보가 난독화되어 포함됩니다.
* **하위 호환 포맷**:
  * `/#detail?series=<...>&libraryId=<...>&repBookId=<...>&displayTitle=<...>`
  * 레거시 명시적 쿼리 파라미터도 계속 복원됩니다.
* **복원 정책 (현재 동작)**:
  * 진입 탭/세션 종류와 무관하게 `#detail?...` 해시가 유효하면 상세 화면 복원을 시도합니다.
  * 딥링크 파싱에 실패하거나 `series`가 비어 있으면 카테고리 뷰로 안전 폴백합니다.
* **인증 주의사항**:
  * 주소 복원은 프론트 라우팅 동작이며, 실제 상세 데이터 조회(`/api/media/detail`)는 로그인 세션이 필요합니다.
  * 비로그인 상태에서는 인증 절차 후 상세 데이터가 로드됩니다.

---

### 💡 대시보드 플러그인 위젯 카드 연동 규격 (Widget Item Click Contract)

대시보드 위젯(플러그인)용 API(`/api/media/dashboard/widgets/<pluginId>/data`)가 반환하는 `items` 리스트의 각 객체에 대해 다음 규칙이 자동으로 프론트엔드(`dashboard.js`) 단에서 융합 적용됩니다.

* **동작 규칙**:
  * 아이템 객체에 외부 링크 `link`가 없는 경우 (또는 `#`인 경우)에만 아래 라우팅 분기가 성립됩니다:
    1. **단일 도서 뷰어 즉시 열기**: `book_id` (또는 `bookId`)와 `file_format` (또는 `format`)이 동시에 존재하는 경우:
       * 해당 카드의 최상위 컨테이너에 클릭 시 `window.openReader(bookId, format, title, pagesRead, totalPages)`를 즉시 실행하도록 이벤트가 지정되며, `cursor: pointer` 스타일이 부여됩니다.
    2. **시리즈 상세 페이지로 이동**: 위 항목이 만족하지 않고 `series_name` (또는 `series`)만 존재하는 경우:
       * 해당 카드의 최상위 컨테이너에 클릭 시 `window.openBookDetail(event, series_name, library_id)` 함수가 작동하며, `cursor: pointer` 스타일이 부여됩니다.
  * 아이템 객체에 외부 링크 `link`가 있는 경우 (예: 외부 도서 리뷰 페이지 등):
    * 해당 클릭 훅은 무시되며, 카드 본문의 타이틀 링크(`<a>` 태그의 아웃링크)를 통해 기존처럼 외부 탭으로 안전하게 이동합니다.
  * 플러그인 개발 및 커스텀 이벤트를 위해, 위젯 카드 엘리먼트(`div.plugin-item-card`)에 `data-series-name`, `data-library-id`, `data-book-id`, `data-file-format` 속성이 항상 자동으로 주입됩니다.

---

## 🧩 8. 플러그인 & 듀얼 UI 아키텍처 API (`plugins` / `metadata_factory`)

### `[GET]` `/api/media/category-plugins`
* **설명**: 사이드바 및 뷰포트에 마운트할 활성화된 카테고리 레벨 플러그인 목록을 반환합니다. (일반 사용자의 경우 권한이 차단된 플러그인은 자동 필터링됨)
* **쿼리 파라미터**:
  * `type` (string, 선택): DB 구분 (`general` / `adult` / `audiobook` / `video`). 플러그인이 `sessions`로 선언한 세션에만 나옵니다(선언이 없으면 `general`)
* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "category_plugins": [
      {
        "id": "stats_dashboard",
        "name": "통계 대시보드 위젯",
        "category_id": "plugin_stats_dashboard",
        "title": "독서 통계 센터",
        "icon": "fa-solid fa-chart-column",
        "order": 90,
        "group_id": null
      }
    ]
  }
  ```

---

### `[GET]` `/api/media/plugins/<plugin_id>/ui`
* **설명**: 플러그인의 카테고리 풀페이지 UI 번들(`index.html`, `style.css`, `script.js`)을 반환합니다. 번들이 없으면 404. 환경설정 화면 번들은 이 API가 아니라 `metadata/plugins/manage` 응답으로 받습니다.
* **URL 파라미터**:
  * `plugin_id` (string, 필수): 플러그인 고유 ID (예: `stats_dashboard`)
* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "plugin_id": "stats_dashboard",
    "bundle": {
      "html": "<div class=\"stats-view-container\">...</div>",
      "css": "/* style.css */",
      "js": "/* script.js */"
    }
  }
  ```

---

### `[GET]` `/api/media/plugins/add-plugin-check`
* **설명**: 비공개(private) 플러그인이 자기 자신의 선택적 활성화 여부를 스스로 판단할 수 있도록 하는 조회 API. 운영자가 `.env`/docker-compose override 또는 DB `settings` 테이블의 `ADD_PLUGIN` 값을 조회 대상 `plugin_id`와 정확히 일치하도록 설정해두지 않는 한 항상 `enabled: false`를 반환합니다. 베타 테스트 단계이므로 현재는 고정된 단일 plugin_id `security-bookoasis-plugin`만 지원하며, 그 외 값은 항상 `enabled: false`입니다. 자세한 사용법은 [guide_plugins.md](./guide_plugins.md#비공개private-플러그인-선택적-활성화-add_plugin-베타-테스트-단계)를 참고하세요.
* **권한**: 없음 (3.3.4부터). 플러그인의 서버 쪽 코드가 세션 없이 호출합니다. 3.3.3 이하는 세션이 없으면 401이라 게이트가 늘 꺼짐으로 판정됩니다.
* **쿼리 파라미터**:
  * `plugin_id` (string, 필수): 활성화 여부를 확인할 플러그인 ID
* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "plugin_id": "security-bookoasis-plugin",
    "enabled": true
  }
  ```
* **참고**: 조회한 `plugin_id` 하나의 일치 여부만 반환하며, 서버에 설정된 `ADD_PLUGIN` 값 자체는 절대 노출하지 않습니다. 기존 `PLUGIN_ENABLED_{id}` DB 토글(관리자 UI on/off)과는 별개의 게이트입니다.

---

### `[GET]` `/api/media/dashboard/widgets/<plugin_id>/data`
* **설명**: 플러그인의 대시보드 미니 위젯 및 카테고리 풀페이지 전용 동적 쿼리 데이터(`stats`, `items`)를 조회합니다.
* **쿼리 파라미터**:
  * `type` (string, 선택): DB 구분 (`general` / `adult`, 기본값: `general`)
  * `limit` (integer, 선택): 위젯 아이템 노출 개수 (기본값: `10`)
* **비고**: 플러그인에 대시보드 UI 번들이 있으면 응답에 `html`, `css`, `js`가 함께 옵니다. `admin_only` 플러그인은 관리자가 아니면 403입니다.

---

### `[GET]` `/api/media/recommendations`
* **설명**: 특정 시리즈 하나를 기준으로 장르/태그/작가 겹침 기반 유사작을 계산해 반환합니다. "스마트 추천" 탭이 최근 읽은 시리즈마다 이 API를 반복 호출해 화면을 구성하지만, 특정 시리즈 하나만 넘기면 되는 범용 API라 도서 상세 페이지 등 다른 화면에서 "비슷한 작품" 그리드를 직접 그릴 때도 그대로 재사용할 수 있습니다(예: 상세 페이지 본문에 자체 추천 그리드를 그리는 플러그인 - 사이드바에 붙는 `detail_sidebar_widget`/`smart_recommend_widget` 계약과 달리 본문 어디에든 자유롭게 배치 가능).
* **권한**: `@login_required`
* **쿼리 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `type` | string | 선택 | DB 구분 (`general`/`adult`, 기본값: `general`) |
  | `series_name` | string | 필수 | 기준 시리즈명 |
  | `library_id` | integer | 선택 | 기준 시리즈가 속한 카테고리 ID (동일 시리즈명이 여러 카테고리에 있을 때 구분용) |
* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "genre": [
      {"id": 101, "series_name": "...", "library_id": 1, "file_format": "cbz", "cover_image": "...", "score": 4}
    ],
    "tags": [...],
    "author": [...],
    "genre_is_fallback": false,
    "tags_is_fallback": false
  }
  ```
* **비고**:
  * `genre`/`tags`/`author` 각각 최대 20건, 겹침 개수(`score`) 내림차순 정렬.
  * 기준 시리즈에 장르/태그 정보가 없으면 `genre_is_fallback`/`tags_is_fallback`이 `true`가 되고 대신 동일 카테고리 최신 등록 시리즈로 채워집니다. `author`는 폴백이 없으며 겹치는 작가가 없으면 빈 배열입니다.
  * 기준 시리즈 자신과 사용자의 최근 읽기 이력에 있는 시리즈는 제외합니다. 이력은 `/api/media/history`와 같은 범위(기본 30건, 설정 `RECENT_BOOKS_LIMIT`)라, 오래전에 읽은 시리즈는 다시 나올 수 있습니다. "다 읽은 책 숨기기" 설정이 켜져 있으면 완독한 시리즈도 이력에서 빠져 추천에 나올 수 있습니다.
  * 응답은 사용자마다 시리즈+카테고리 단위로 최대 1시간 캐시됩니다. 접근 권한이 없는 카테고리의 시리즈는 나오지 않습니다.

---

### `[GET]` `/api/media/detail-sidebar-widgets`
* **설명**: 도서 상세 페이지 사이드바에 마운트할, `detail_sidebar_widget`을 선언한 활성화된 플러그인들의 위젯 데이터를 한 번에 반환합니다(목록 조회 + 데이터 조회를 한 호출로 통합). 여러 플러그인이 선언하면 `order` 오름차순으로 정렬되어 나란히 쌓입니다. 자세한 계약 설명은 [guide_plugins.md](./guide_plugins.md)의 "도서 상세 페이지 사이드바 위젯" 절 참고.
* **권한**: `@login_required`
* **쿼리 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `type` | string | 선택 | DB 구분 (`general`/`adult`/`audiobook`/`video`, 기본값: `general`) |
  | `series_name` | string | 선택 | 대상 시리즈명 (플러그인의 `get_detail_sidebar_data(db_type, context)`에 `context.series_name`으로 전달) |
  | `library_id` | integer | 선택 | 대상 카테고리 ID (`context.library_id`로 전달) |
  | `book_id` | integer | 선택 | 대상 대표 도서 ID (`context.book_id`로 전달) |
  | `author` / `genre` / `tags` | string | 선택 | 참고용 부가 컨텍스트 (`context`에 그대로 전달) |
* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "widgets": [
      {
        "id": "author_other_books",
        "title": "이 작가의 다른 도서",
        "items": [
          {"book_id": 42, "series_name": "다른 시리즈", "library_id": 1, "cover": "/covers/xxx.webp", "file_format": "zip"}
        ]
      }
    ]
  }
  ```
* **아이템 스키마**: 대시보드 위젯(`/api/media/dashboard/widgets/<plugin_id>/data`)의 `items`와 동일한 공용 스키마를 공유합니다 - `item_type: "metric"`(자유 형식 카드), `link`(외부 URL 카드), `book_id`/`series_name`(+선택적 `library_id`/`file_format`/`cover`/`title`, 코어 도서로 연결되는 카드) 세 종류.
* **비고**: `items`가 비어 있는 플러그인은 응답의 `widgets` 배열에서 제외됩니다(프런트가 빈 섹션을 그리지 않음). 플러그인 중 하나가 예외를 던져도 나머지 플러그인 응답에는 영향 없이 해당 플러그인만 건너뜁니다.

---

### `[GET]` `/api/media/smart-recommend-widgets`
* **설명**: "스마트 추천" 화면(사이드바 메뉴, 최근 읽은 시리즈마다 코어가 장르/태그/작가 겹침으로 추천을 계산해 보여주는 화면)에 덧붙일, `smart_recommend_widget`을 선언한 활성화된 플러그인들의 섹션 데이터를 반환합니다. `/api/media/detail-sidebar-widgets`와 완전히 동일한 집계 방식이며(화면만 다름), 응답 스키마도 동일합니다. 프런트(`tab_smart_recommend.js`)는 이 위젯들을 코어 기본 섹션(장르/태그/작가)보다 먼저, `order` 오름차순으로 렌더링합니다.
* **권한**: `@login_required`
* **쿼리 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `type` | string | 선택 | DB 구분 (기본값: `general`) |
  | `series_name` | string | 선택 | 대상 시리즈명 (`context.series_name`으로 전달) |
  | `library_id` | integer | 선택 | 대상 카테고리 ID (`context.library_id`로 전달) |
* **응답 예시 / 아이템 스키마**: `/api/media/detail-sidebar-widgets`와 동일. `context`에는 `series_name`/`library_id`만 담겨 전달됩니다(도서 상세 사이드바보다 정보가 적음에 주의).
* **참조 구현**: [sample_plugins/metadata/series_official_relations](../sample_plugins/metadata/series_official_relations/) - `detail_sidebar_widget`과 `smart_recommend_widget`을 동시에 채우는 예제.

---

### `[GET]` `/api/media/plugins/load-status`
* **설명**: 관리자 대시보드 상단 플러그인 상태 패널용 API. 조회 시점에 플러그인 discovery를 1회 갱신한 뒤, 플러그인별 최신 로드 성공/실패 상태와 최근 상태 변화 이력을 반환합니다. 세션 쿠키 인증이라 외부 프로그램은 대신 `/api/webhook/plugins/status`(토큰 인증)를 사용해야 합니다.
* **권한**: `@admin_required`
* **응답 형식**: `/api/webhook/plugins/status`와 동일(위 6번 섹션 참고)

---

### `[GET]` `/api/media/metadata/plugins/manage`
* **설명**: 관리자 환경설정 탭에서 전체 등록된 플러그인 및 샘플 업데이트 상태 목록을 조회합니다.
* **권한**: `@admin_required`

---

### `[POST]` `/api/media/metadata/plugins/toggle`
* **설명**: 특정 플러그인의 활성화/비활성화 상태를 설정하고 영구 반영합니다.
* **권한**: `@admin_required`
* **Content-Type**: `application/x-www-form-urlencoded` (**JSON 본문은 읽지 않아 400이 됩니다**)
* **요청 파라미터**:
  * `plugin_id` (string, 필수)
  * `enabled` (string, 선택): `1` = 켜기, `0` = 끄기 (기본값: `1`)
  * `type` (string, 선택): DB 스코프 (기본값: `general`)

---

### `[POST]` `/api/media/metadata/plugins/save-config`
* **설명**: 플러그인 환경설정 카드 폼에서 변경된 스키마 설정값(`config_schema`)을 저장합니다.
* **권한**: `@admin_required`
* **요청 파라미터** (JSON 또는 form): `plugin_id`(필수), `config`(필수), `type`(선택, 기본값 `general`)

---

### 도서 컨텍스트 메뉴 플러그인 액션 API (범용 플러그인 RPC)
도서 카드(대시보드/목록/상세 공통) 우클릭 메뉴에 플러그인 항목을 노출/실행하기 위한 API 쌍입니다.
`action_id`/`context`는 호출자가 완전히 자유롭게 구성할 수 있어, 실제 도서 컨텍스트 메뉴가 아닌
**플러그인 자신의 설정 화면(`settings.js`)에서도 그대로 재사용해 임의의 백엔드 동작(예: "지금
동기화" 버튼)을 트리거하는 범용 RPC 경로로 흔히 쓰입니다** - 이 경우 새 코어 라우트를 만들
필요 없이 `run_context_menu_action(db_type, action_id, context)`에 원하는 `action_id`를 자체
정의해서 처리하면 됩니다. 참조 구현: [sample_plugins/metadata/series_official_relations](../sample_plugins/metadata/series_official_relations/)의 `sync_now`/`sync_status` 액션.

#### `[POST]` `/api/media/context-menu/book/plugins`
* **설명**: 활성화된 플러그인들의 `get_context_menu_items(db_type, context)`를 모두 호출해 도서 컨텍스트 메뉴 항목을 동적으로 조회합니다. `plugin_name` 기준으로 프런트에서 자동 그룹화됩니다.
* **권한**: `@login_required`
* **요청 바디 (JSON)**: `{"type": "general", "context": {"book_id": 1, "book_title": "...", "is_volume_detail": false, "library_id": 1}}`
* **응답 예시 (200 OK)**: `{"success": true, "items": [{"plugin_id": "naver_book", "plugin_name": "네이버 도서 검색", "id": "open_vendor_search", "label": "벤더 사이트에서 제목 검색", "icon": "fa-solid fa-up-right-from-square"}]}`

#### `[POST]` `/api/media/context-menu/book/plugins/action`
* **설명**: 선택된 플러그인 액션을 실행합니다 - `provider.run_context_menu_action(db_type, action_id, context)`을 그대로 호출하고 반환값을 그대로 응답으로 돌려줍니다.
* **권한**: `@login_required` (관리자 전용으로 제한하고 싶은 액션은 플러그인 코드 내부에서 `flask.session.get('role') == 'admin'`으로 직접 체크해야 함 - 라우트 자체는 admin 여부를 구분하지 않음)
* **요청 바디 (JSON)**:
  | 필드 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `type` | string | 선택 | DB 구분 (기본값: `general`) |
  | `plugin_id` | string | 필수 | 대상 플러그인 ID |
  | `action_id` | string | 필수 | 플러그인이 자체 정의한 액션 식별자 (자유 문자열) |
  | `context` | object | 선택 | 플러그인에 그대로 전달되는 임의의 JSON 객체 |
* **응답**: 플러그인의 `run_context_menu_action()` 반환값을 그대로 전달 (`{'success': True, 'message': ..., 'open_url': ...}` 또는 `{'success': False, 'error': ...}` 등 - 플러그인마다 자유). `success: false`면 HTTP 400으로 응답합니다.
* **비고**: EPUB/TXT 하이라이트(주석) 컨텍스트 메뉴에는 동일한 구조의 `/api/media/context-menu/annotation/plugins`(목록)와 `/api/media/context-menu/annotation/plugins/action`(실행)이 있습니다 - `context`에 `annotation_id`/`book_id`/`quote`/`note` 등이 자동으로 채워져 전달된다는 점만 다릅니다.
* **컨텍스트 메뉴 외 용도 재사용 예시**: 이 라우트는 이름과 달리 실제로는 "plugin_id + action_id + context를 그대로 플러그인에 전달"하는 범용 RPC라, 우클릭 메뉴가 아닌 용도(플러그인 자체 데이터 조회 등)에도 그대로 쓰입니다. [sample_plugins/metadata/series_official_relations](../sample_plugins/metadata/series_official_relations/)는 관리자용 동기화 트리거(`action_id: "sync_now"`/`"sync_status"`)뿐 아니라, 다른 플러그인이 이 플러그인의 전용 테이블(`plugin_series_official_relations`)을 직접 몰라도 되도록 `action_id: "get_relations"`(`context: {series_name, library_id}` → `relation_type`을 포함한 원본 관계 목록 반환)도 같은 경로로 제공합니다 - 코어에 새 라우트나 DB 접근을 추가하지 않고, 플러그인 전용 데이터를 다른 플러그인(예: 도서 상세 본문에 자체 "연관작" 그리드를 그리는 플러그인)이 재사용하고 싶을 때의 표준 패턴입니다.
  * **호출 예시 (`get_relations`)**:
    ```js
    const res = await fetch('/api/media/context-menu/book/plugins/action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        type: dbType,               // 'general' | 'adult'
        plugin_id: 'series_official_relations',
        action_id: 'get_relations',
        context: { series_name: seriesName, library_id: libraryId },
      }),
    });
    const data = await res.json();
    // data.items: [{ book_id, series_name, library_id, cover, file_format, relation_type }, ...]
    ```
    ```json
    {
      "success": true,
      "items": [
        {
          "book_id": 4821,
          "series_name": "...",
          "library_id": 1,
          "cover": "/covers/....jpg",
          "file_format": "cbz",
          "relation_type": "spinoff"
        }
      ]
    }
    ```

---

### 플러그인용 외부 도메인 웹뷰 / 프록시 API (`plugin_webview_routes`)
플러그인은 자체 Flask 라우트를 등록할 수 없으므로, 외부 URL을 서버에서 대신 fetch해야 하는 플러그인은 아래 코어 공용 엔드포인트를 재사용합니다. 클라이언트에서는 원시 엔드포인트 대신 `window.BookOasisPlugin.getProxyUrl()` / `getStreamProxyUrl()` / `openWebview()` / `downloadToLibrary()`를 쓰는 것이 정석입니다 (자세한 사용법은 [guide_plugins.md §10](./guide_plugins.md#10--외부-도메인-웹뷰--다운로드-api) 참고). 모든 요청은 관리자가 [설정 > 외부 도메인] 탭에 등록한 화이트리스트(서버 전체 공용) + SSRF 방어(`services/ssrf_guard.py`: 사설/루프백/링크로컬 IP 차단, 리다이렉트 매 hop 재검증)를 통과해야 합니다.

#### `[GET]` `/api/webview/whitelist`
* **설명**: 서버 전체에 적용되는 외부 도메인 화이트리스트를 조회합니다. 사용자별 목록이 아닙니다.
* **권한**: `@login_required`
* **응답 예시 (200 OK)**: `{"success": true, "domains": [{"pattern": "example.com", "added_at": "2026-08-30T00:00:00Z"}]}`

#### `[POST]` `/api/webview/whitelist`
* **설명**: 도메인 패턴(`example.com` 또는 `*.example.com`)을 화이트리스트에 추가합니다. 이미 등록되어 있으면 멱등하게 성공 처리됩니다.
* **권한**: `@admin_required`
* **요청 파라미터**: `{"domain": "example.com"}`

#### `[DELETE]` `/api/webview/whitelist`
* **설명**: 화이트리스트에서 도메인을 제거합니다(존재 여부와 무관하게 항상 성공).
* **권한**: `@admin_required`
* **요청 파라미터**: `{"domain": "example.com"}` (쿼리스트링 `?domain=`도 허용)

#### `[GET, POST]` `/api/webview/proxy`
* **설명**: URL 하나를 서버가 대신 fetch해서 그대로 반환하는 범용 프록시. HTML 응답이면 상대경로 자산이 원본 사이트 기준으로 풀리도록 `<base href="...">`를 자동 주입합니다. 텍스트/JSON/작은 파일용이며, 응답 본문 전체를 메모리에 15MB까지 캡해서 읽습니다 — 실시간 스트림에는 쓰지 마십시오(아래 `hls-proxy` 참고).
* **권한**: `@login_required`
* **쿼리 파라미터**: `url` (string, 필수) — 대상 URL (`http`/`https`만 허용)
* **POST(바디 릴레이)**: 요청 바디를 그대로 대상 URL로 릴레이하고 응답을 캐시/재작성 없이 그대로 돌려줍니다 — DRM 라이선스 요청 등 브라우저에서 직접 POST하면 CORS로 막히는 외부 API를 우회할 때 사용합니다. 요청 바디는 256KB, 응답 바디는 1MB로 별도 캡됩니다(앱 전역 업로드 캡보다 훨씬 타이트). `Content-Type` 헤더는 있으면 그대로 업스트림에 전달됩니다.
* **에러**: 화이트리스트 미등록(403), 사설 IP 해석(403), 응답 초과(413), 요청 바디 초과(413, `request_body_too_large`), scheme 오류(400) 등 — `{"success": false, "error": "<사유코드>", "message": "<한글 설명>"}`

#### `[GET, POST]` `/api/webview/hls-proxy`
* **설명**: 실시간 스트림(HLS 등) 재생 전용 프록시. `.m3u8` 플레이리스트는 서버가 받아서 안의 세그먼트/키(`URI="..."`) URL을 전부 이 프록시 경유 URL로 재작성해 돌려주고, 세그먼트(`.ts` 등) 요청은 메모리 버퍼링 없이 그대로 스트리밍 pass-through됩니다. https로 서빙되는 페이지에서 http 스트림을 재생할 때(mixed-content 회피)나 대상 서버가 CORS를 열어주지 않는 경우에 사용합니다.
* **권한**: `@login_required`
* **쿼리 파라미터**: `url` (string, 필수) — 대상 `.m3u8`/세그먼트 URL(GET) 또는 라이선스 서버 등 POST 대상 URL
* **요청 헤더**: `Range` (선택, GET) — 지정 시 업스트림으로 그대로 전달됩니다.
* **응답(GET)**: 플레이리스트는 재작성된 텍스트(`Content-Type: application/vnd.apple.mpegurl`, `Cache-Control: no-store`), 세그먼트는 원본 `Content-Type`을 유지한 채 스트리밍됩니다. 플레이리스트 텍스트 자체는 2MB로 캡되지만(세그먼트/미디어 바이너리는 캡 없음), 응답 크기 제한이 없으므로(라이브 스트림 전제) 일반 파일 다운로드에는 쓰지 마십시오.
* **POST(바디 릴레이)**: Widevine/PlayReady 등 DASH DRM 라이선스 서버처럼 바디가 있는 POST가 필요하고 CORS로 막히는 외부 엔드포인트를 우회할 때 사용합니다. `/api/webview/proxy`의 POST와 동일한 구현(`_relay_post_body`)을 공유하며, 요청 256KB/응답 1MB 캡도 동일합니다 — 플레이리스트 재작성이나 스트리밍 로직과는 무관하게 응답을 그대로 통과시킵니다.
* **에러**: `/api/webview/proxy`와 동일한 사유코드 체계를 씁니다.
* **참고 구현**: `test/m3u_player-main/m3u_player/script.js`

#### `[GET]` `/api/webview/logo-cache`
* **설명**: 방송사 로고/아티스트 썸네일처럼 소스마다 도메인이 제각각인 외부 이미지를 `<img src>`용 로컬 캐시 URL로 서빙합니다. 위 두 엔드포인트와 달리 **화이트리스트 등록이 필요 없습니다** — 이미지는 실행 가능한 콘텐츠가 아니라 위험도가 낮고, 도메인 단위 등록을 요구하면 실사용이 불가능하기 때문입니다. 대신 `services/ssrf_guard.py`(화이트리스트 없는 버전)로 사설/루프백 IP만 차단합니다. 서버는 URL당 **최초 1회만** 원본을 받아 WebP로 변환해 로컬(`covers/plugin_logo/<md5>.webp`)에 캐싱하고, 이후 동일 URL 요청은 로컬 파일을 그대로 서빙합니다(`send_cached_cover_file` — ETag/`Cache-Control: public, max-age=86400`).
* **권한**: `@login_required`
* **쿼리 파라미터**: `url` (string, 필수) — 대상 이미지 URL (`http`/`https`만 허용)
* **응답**: 성공 시 WebP 이미지 바이너리. 실패 시(URL 오류, 사설 IP, 다운로드 실패, 2MB 초과 등) `{"success": false, "error": "fetch_failed", "message": "..."}` + 502.
* **응답 크기 제한**: 2MB (로고/썸네일 전제 — 일반 사진/큰 이미지에는 부적합)
* **재사용 예시**: M3U/IPTV 플레이어(방송사 로고)뿐 아니라 mp3/팟캐스트 플레이어의 앨범 아트, RSS 리더의 파비콘 등 여러 외부 도메인에서 자잘한 이미지를 긁어와야 하는 플러그인 전반에 재사용할 수 있습니다.

---

#### `[POST]` `/api/webview/download`
* **설명**: URL의 파일을 서버가 대신 다운로드해 지정한 라이브러리의 물리 경로에 저장하고, 지원 확장자(`.zip .cbz .epub .pdf .txt`)면 즉시 스캐너로 임포트합니다.
* **권한**: `@login_required` (+ 대상 `library_id`에 대한 사용자 접근 권한 필요, 실패 시 403)
* **요청 파라미터**: `{"url": "https://...", "library_id": 12, "db_type": "general", "folder": "시리즈명"}` (`db_type` 생략 시 `general`, `folder` 생략 시 라이브러리 루트에 저장. `folder`는 루트 아래 하위 폴더로 4단계까지, `..`·루트 밖 경로는 400)
* **응답 예시 (200 OK)**: `{"success": true, "filename": "book.epub", "folder": "시리즈명", "imported_as_book": true}` — 지원 확장자가 아니면 `imported_as_book: false` + `warning: "unsupported_format"`, 임포트는 됐지만 스캔에 실패하면 `scan_error` 필드가 추가됩니다.
* **응답 크기 제한**: 500MB

---

## 🛡️ 9. 사용자 권한 관리 & 휴지통 API (`permissions` / `trash`)

### `[GET]` `/api/admin/permissions`
* **설명**: 전체 사용자 계정 목록 및 물리 카테고리/플러그인 접근 권한 매트릭스 정보를 조회합니다.
* **권한**: `@admin_required`
* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "users": [{"id": 1, "username": "admin", "role": "admin", "has_adult_access": 1}],
    "sessions": [{"id": "general", "title": "일반 도서", "subtitle": "...", "kind": "matrix"}],
    "matrices": {
      "general": {
        "categories": [
          {"id": 1, "name": "일반 소설", "db_type": "general"},
          {"id": "plugin_stats_dashboard", "name": "🧩 독서 통계 센터", "db_type": "plugin"}
        ],
        "permissions": {
          "1": {"general_1": true, "general_plugin_stats_dashboard": true}
        }
      },
      "audiobook": {"categories": [], "permissions": {}},
      "video": {"categories": [], "permissions": {}}
    }
  }
  ```

---

### `[POST]` `/api/admin/permissions/update`
* **설명**: 특정 사용자 계정의 라이브러리 카테고리 또는 플러그인 접근 권한 토글을 개별 변경합니다.
* **권한**: `@admin_required`
* **요청 파라미터**:
  ```json
  {
    "user_id": 2,
    "library_id": "plugin_stats_dashboard",
    "has_access": true,
    "target_db": "plugin"
  }
  ```
* **비고**: `target_db`는 `general` / `audiobook` / `video` / `plugin`(기본값: `general`). `library_id`가 `plugin_`으로 시작하면 플러그인 권한으로 처리합니다. 성인 서재는 카테고리별이 아니라 `update-adult`로 켜고 끕니다.

### `[POST]` `/api/admin/permissions/bulk-update` / `/api/admin/permissions/copy-from-user`
* **설명**: 카테고리 권한을 한 번에 바꿉니다. 응답은 둘 다 `{success, applied, errors: [{index, error}]}`이고, 일부가 실패해도 200이므로 `errors`를 확인하십시오.
* **권한**: `@admin_required`
* **`bulk-update` 본문**: `{"changes": [{"user_id": 2, "library_id": 1, "has_access": true, "target_db": "general"}]}`
* **`copy-from-user` 본문**: `{"source_user_id": 2, "target_user_ids": [3, 4], "target_db": "general"}`

---

### `[POST]` `/api/admin/permissions/update-adult`
* **설명**: 특정 사용자 계정의 성인 서재 접근 허용 여부를 글로벌 변경합니다. 오디오북과 영상 강좌는 같은 형식의 `update-audiobook`(`has_audiobook_access`), `update-video`(`has_video_access`)를 씁니다.
* **권한**: `@admin_required`
* **요청 본문**: `{"user_id": 2, "has_adult_access": true}`

---

### `[POST]` `/api/admin/permissions/update-download`
* **설명**: 특정 사용자 계정의 파일 다운로드(EPUB/PDF/TXT) 허용 여부를 글로벌 변경합니다.
* **권한**: `@admin_required`
* **요청 파라미터**:
  ```json
  {
    "user_id": 2,
    "has_download_access": false
  }
  ```

---

### `[POST]` `/api/admin/permissions/update-content-rating`
* **설명**: 특정 사용자 계정의 콘텐츠 등급 최대 허용치(0=전체이용가/15=15세이상/18=18세이상/19=성인망가/20=포르노)를 글로벌 변경합니다. 일반 도서관 내 도서의 `books_lv` 컬럼 또는 성인 장르/태그 키워드 매칭으로 판정된 등급이 이 값을 초과하면 열람(뷰어/다운로드)이 차단됩니다. ComicInfo 등급은 `M`=18, `R18`=19, `Adult Only 18+`=20으로 분류합니다.
* **권한**: `@admin_required`
* **요청 파라미터**:
  ```json
  {
    "user_id": 2,
    "content_rating_max": 15
  }
  ```

---

### `[GET]` `/api/admin/trash`
* **설명**: 소프트 삭제(`is_deleted = 1`) 처리되어 휴지통에 보관된 도서 메타데이터 목록을 조회합니다.
* **권한**: `@admin_required`
* **응답**: `{success, general: [], adult: [], audiobook: [], video: []}`

---

### `[POST]` `/api/admin/trash/restore`
* **설명**: 휴지통에 보관된 선택 도서들을 정상 복구합니다.
* **권한**: `@admin_required`
* **요청 본문**: `{"db_type": "general", "book_ids": [1, 2]}`

---

### `[POST]` `/api/admin/trash/empty`
* **설명**: 휴지통에 보관된 도서의 DB 기록(메타데이터, 읽기 이력, 즐겨찾기, 책갈피 등)과 더 쓰이지 않는 표지 이미지를 영구 삭제합니다. 책 원본 파일은 지우지 않습니다.
* **권한**: `@admin_required`
* **요청 본문**: `{"db_type": "general", "library_id": 1, "book_ids": [1, 2]}`. `book_ids`를 빼면 그 카테고리 전체, `library_id`까지 빼면 그 DB의 휴지통 전체입니다.

---

## 🤖 9.5 MCP 승인 대기 큐 API (`mcp_pending_changes`)

MCP 서버(`tools/mcp_server.py`)의 Tier B 쓰기 도구(`propose_bulk_book_metadata_update`, `propose_bulk_set_favorite`)가 만든 "제안"을 관리자가 검토·승인/거부하는 API입니다. 자세한 설계는 `docs/guide_mcp_server.md`의 "쓰기 툴 (Tier B)" 절을 참고하세요.

### `[GET]` `/api/admin/mcp-pending-changes`
* **설명**: 대기 중인(또는 지정한 상태의) MCP 변경 제안 목록을 조회합니다.
* **권한**: `@admin_required`
* **쿼리 파라미터**: `status` (선택, `pending`/`approved`/`rejected`. 생략 시 전체)
* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "changes": [
      {
        "id": 5, "tool_name": "bulk_update_book_metadata", "db_type": "general",
        "target": "3개 시리즈", "status": "pending", "created_at": "2026-09-15 10:00:00",
        "payload": {"series_names": ["..."], "library_id": "all", "fields": {"genre": "..."}},
        "preview": {"시리즈명": {"genre": {"before": "구값", "after": "새값"}}}
      }
    ]
  }
  ```

---

### `[POST]` `/api/admin/mcp-pending-changes/<int:change_id>/approve`
* **설명**: 제안을 승인해 실제로 서재 DB에 반영합니다. `MCP_WRITE_ENABLED` 설정과 무관하게 항상 동작합니다(이미 인증된 관리자 웹 세션의 액션이므로).
* **권한**: `@admin_required`
* **응답 예시 (200 OK)**: `{"success": true, "change_id": 5, "results": {"시리즈명": {"success": true, "changed": {...}}}}`
* **오류**: 이미 처리된(`approved`/`rejected`) 제안이거나 존재하지 않는 id면 400.

---

### `[POST]` `/api/admin/mcp-pending-changes/<int:change_id>/reject`
* **설명**: 제안을 거부합니다. DB에는 아무 것도 반영되지 않습니다.
* **권한**: `@admin_required`
* **요청 파라미터**: `{"note": "거부 사유 (선택)"}`
* **응답 예시 (200 OK)**: `{"success": true, "change_id": 5}`

---

## ⚡ 10. 스캐너 & 비동기 작업 큐 API (`scan` / `system`)

### `[GET]` `/api/system/status`
* **설명**: 상단 🔔 알림 패널과 카테고리 스피너가 사용하는 경량 실시간 상태 API입니다. 실행 중 작업 1건, 대기 작업 목록, DB 튜닝 여부와 알림 목록(`notifications[]`)을 반환합니다.
* **권한**: 로그인 사용자 (`@login_required`)
* **캐시 정책**: `no-store`, `no-cache`
* **쿼리 파라미터**:
  * `type` (string, 선택): DB 스코프 (4종, 기본값: `general`)
* **갱신 주기**: 기본 웹 UI에서 2초마다 조회합니다. 기존 카테고리 스피너와 스캔 활동 패널이 같은 응답을 공유하므로 추가 폴링은 발생하지 않습니다.
* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "is_active": true,
    "tasks": [
      "[판타지 소설 (general)] 카테고리 도서 자동 스캔 동기화 진행 중...",
      "스캔 대기열: 1건"
    ],
    "raw_status": {
      "running": {
        "type": "library_scan",
        "key": "library_scan_general_12",
        "kwargs": {
          "db_type": "general",
          "library_id": 12
        },
        "enqueued_at": "2026-08-08 10:00:00",
        "started_at": "2026-08-08 10:00:03",
        "stage": null,
        "elapsed_seconds": 42,
        "library_name": "판타지 소설"
      },
      "pending": [
        {
          "type": "cover_scan",
          "key": "cover_scan_general_13",
          "kwargs": {
            "db_type": "general",
            "library_id": 13
          },
          "enqueued_at": "2026-08-08 10:00:05",
          "stage": null,
          "library_name": "일반 만화"
        }
      ],
      "recent_book_scans": []
    },
    "tts_pregen": null,
    "system_warnings": [],
    "notifications": [],
    "has_running": true,
    "has_pending": true,
    "pending_count": 1
  }
  ```
* **필드 참고**:
  * `is_active`: 실행/대기 작업 또는 DB 튜닝이 하나라도 있으면 `true`
  * `tasks`: 사용자 표시용 상태 문구 배열
  * `raw_status.running`: 현재 실행 작업 1건 또는 `null`
  * `raw_status.pending`: 대기 작업 배열
  * `raw_status.recent_book_scans`: 최근 끝난 개별 도서 스캔
  * `tts_pregen`: 음성 미리 만들기 상태, `system_warnings`: 시스템 경고(관리자만)
  * `stage`: 워커가 세부 단계를 기록한 경우에만 값이 있으며 일반 스캔에서는 `null`일 수 있음
  * 파일 단위 진행률이나 현재 파일 경로는 현재 응답 계약에 포함되지 않음
  * `notifications`: 알림센터 공통 항목 배열 (`services/notification_service.py`). 로그인 사용자 기준으로 이미 걸러져 있다
    (스캔·문제 카드·시스템 경고는 관리자만, 음성 미리 만들기는 요청자 본인 + 관리자). 항목 필드:
    `id`, `track_key`, `kind`(`problem`/`running`/`recent`), `tone`(`error`/`running`/`new`/`done`/`muted`/`notice`),
    `source`(`scan`/`tts`/`system`/`problem`/`plugin`), `severity`, `title` 또는 `title_key`+`title_vars`,
    `detail`(`[{key, vars}]` i18n 조각), `raw_detail`, `target`, `actions`, `progress`, `created_at`/`updated_at`(타임존 포함 ISO),
    `read`, 문제 카드는 `card`(`group_key`, `code`, `library`, `open_count`, `plugin` 등). 순서: 문제 → 진행 중 → 최근 완료(7일, 최대 50건)

---

### `[POST]` `/api/media/libraries/<int:library_id>/scan`
* **설명**: 지정한 라이브러리 카테고리의 풀 비동기 스캔 작업을 백그라운드 큐에 등록합니다.
* **권한**: `@admin_required`
* **요청 파라미터**:
  * `type` (string, 선택): DB 스코프 (기본값: `general`)
  * `force` (boolean/string, 선택): 강제 스캔 여부 (`true` / `1`)

---

### `[POST]` `/api/media/libraries/<int:library_id>/scan-path`
* **설명**: 라이브러리 전체를 다시 훑는 주기/전체 스캔과 달리, 방금 파일시스템에 추가/변경된 **도서 1권이 들어있는 폴더 또는 시리즈 폴더 하나만** 즉시 스캔하여 등록/갱신합니다. (도서 1권이라도 파일 단독이 아니라 그 파일이 들어있는 **폴더**를 대상으로 합니다 — 아래 `path` 설명 참고) 백그라운드 큐에 적재되지 않고 **동기(sync) 방식**으로 요청 응답 시점에 스캔이 완료되며, 이동/삭제 동기화도 해당 하위 경로로만 한정되어 라이브러리의 다른 도서에는 영향을 주지 않습니다.
* **권한**: `@admin_required` (세션 쿠키 로그인 필요 — 아래 "외부 연동 시 인증" 참고)
* **Content-Type**: `application/x-www-form-urlencoded`
* **요청 파라미터**:
  | 파라미터명 | 타입 | 필수여부 | 설명 |
  | :--- | :--- | :--- | :--- |
  | `type` | string | 선택 | DB 스코프 (`general` / `adult` / `audiobook`, 기본값: `general`) |
  | `path` | string | 필수 | 스캔할 폴더의 **라이브러리 `physical_path` 루트 기준 상대경로** (예: `작가A/시리즈B`). 라이브러리에 루트 경로가 여러 줄로 설정된 경우 각 루트에 순서대로 결합해 실제 존재하는 경로를 찾습니다. |
  | `force` | boolean/string | 선택 | 강제 재스캔 여부 (`true` / `1`). 이미 등록된 파일도 메타데이터를 다시 병합합니다. |

> ℹ️ **스캔 단위는 폴더입니다.** `작가A/시리즈B/03권.zip` 같은 파일 경로를 넘기면 그 파일이 있는 폴더(`작가A/시리즈B`)를 스캔합니다.
> 폴더 단위로 스캔하는 이유는 정확성입니다 — `info.xml`/`kavita.yaml` 같은 시리즈 메타데이터 파일은 폴더 전체 목록을 봐야 인식되므로, 파일 하나만 보면 메타데이터가 누락됩니다.
> 시리즈 폴더 전체가 아니라 볼륨 1권만 바뀐 경우에도, 상위 폴더(해당 볼륨이 들어있는 디렉토리) 단위로 호출하십시오. 같은 폴더의 기존 파일들은 `mtime`/`size` 비교로 자동 스킵되므로 재스캔 비용은 크지 않습니다.

* **동작 방식**:
  * `path`는 절대경로가 아니라 라이브러리 루트 아래의 상대경로입니다. 서버가 해당 라이브러리의 `physical_path`(멀티라인일 경우 각 줄)와 결합해 실제 존재하는 절대경로를 찾고, 결합 결과가 루트 바깥으로 벗어나면(`..` 등 경로 탈출) 거부합니다.
  * `type=audiobook`인 경우 기존 오디오북 전용 스캐너(`scan_audiobook_library`)를 그대로 재사용합니다.
  * 일반 도서(`general`/`adult`)는 지정한 하위 폴더(그 안의 하위 폴더 포함)만 순회하며, 신규 파일은 등록, 기존 파일은 메타/커버/오프셋을 갱신합니다.

* **요청 예시 (curl)**:
  ```bash
  curl -X POST "http://your-bookoasis-ip:5930/api/media/libraries/12/scan-path" \
    -b cookies.txt \
    -d "type=general" \
    -d "path=작가A/신작 시리즈" \
    -d "force=false"
  ```

* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "message": "지정한 경로의 스캔 및 등록이 완료되었습니다."
  }
  ```

* **응답 예시 (404 - 경로를 찾을 수 없음)**:
  ```json
  {
    "success": false,
    "error": "해당 경로를 라이브러리 내에서 찾을 수 없습니다."
  }
  ```

* **외부 연동 시 인증**: 이 엔드포인트는 `/api/webhook/scan`과 달리 토큰 기반이 아니라 관리자 세션 쿠키 인증입니다. 외부 프로그램에서 호출하려면 먼저 `/login`에 관리자 계정으로 `POST`하여 세션 쿠키를 발급받고, 이후 요청에 동일 쿠키를 포함해야 합니다.
  ```bash
  # 1) 로그인하여 세션 쿠키 저장
  curl -c cookies.txt -X POST "http://your-bookoasis-ip:5930/login" \
    -d "username=admin" -d "password=your_password"

  # 2) 저장된 쿠키로 특정 경로 스캔 요청
  curl -b cookies.txt -X POST "http://your-bookoasis-ip:5930/api/media/libraries/12/scan-path" \
    -d "type=general" -d "path=작가A/신작 시리즈"
  ```
* **비고**: 응답이 올 때까지 스캔이 동기적으로 실행되므로, 대용량 시리즈(수백 권 단위)를 대상으로 호출하면 응답 지연이 길어질 수 있습니다. 폴더 하나(단행본/시리즈 1개) 단위 호출을 권장합니다.

---

### `[POST]` `/api/media/libraries/<int:library_id>/cancel-scan`
* **설명**: 지정한 라이브러리의 `scan_status`를 `cancelling`으로 변경하여 진행 중 스캔(카테고리 스캔 또는 표지 스캔)에 취소를 요청합니다. 실행 중인 스캔이 없으면 `409`.
* **권한**: `@admin_required`
* **주의**: 실행 프로세스를 즉시 강제 종료하는 API가 아니며, 워커가 취소 상태를 확인한 시점에 중단됩니다. 대기 작업 제거는 `/api/media/system/queue/cancel`을 사용합니다.

---

### `[POST]` `/api/media/libraries/<int:library_id>/scan-covers`
* **설명**: 지정한 라이브러리의 표지 전용 스캔(`cover_scan`)을 대기열에 등록합니다.
* **권한**: `@admin_required`
* **요청 파라미터**:
  * `type` (string, 선택): DB 스코프 (기본값: `general`). `general`·`adult`·`audiobook`·`video`, 그 밖의 값은 `400`
* **동작**: `/cancel-scan`으로 멈출 수 있고, 멈추기 전에 만든 표지는 그대로 남는다. 도서는 표지를 다시 추출하고, 오디오북·영상 강좌는 표지 소스(폴더 이미지 → 메타 URL → metadata.json 내장 표지)를 다시 고른 뒤 표지 캐시를 다시 만든다. 곡·회차 파일은 읽지 않는다.

---

### `[POST]` `/api/media/libraries/scan-all`
* **설명**: 등록된 전체 카테고리 서재에 대해 일괄 스캔을 백그라운드 큐에 스케줄링합니다.
* **권한**: `@admin_required`
* **요청 파라미터** (form): `type`(선택, 기본값 `general`), `force`(선택, `true` / `1`), `group_id`(선택, 그 가상 그룹의 카테고리만)

---

### `[GET]` `/api/media/system/queue`
* **설명**: 관리자 큐 화면에서 실행 중 작업 1건과 대기 작업 목록을 조회합니다. 최근 끝난 개별 도서 스캔은 `recent_book_scans`에 나오고, 숫자 진행률은 없습니다.
* **권한**: `@admin_required`
* **응답 구조**:
  ```json
  {
    "success": true,
    "queue": {
      "running": {
        "type": "library_scan",
        "key": "library_scan_general_12",
        "kwargs": {"db_type": "general", "library_id": 12},
        "enqueued_at": "2026-08-08 10:00:00",
        "started_at": "2026-08-08 10:00:03",
        "stage": null,
        "library_name": "판타지 소설 (general)"
      },
      "pending": [],
      "recent_book_scans": []
    }
  }
  ```

---

### `[POST]` `/api/media/system/queue/clear`
* **설명**: 대기 중인 모든 백그라운드 작업을 취소하고 큐를 초기화합니다.
* **권한**: `@admin_required`

---

### `[POST]` `/api/media/system/queue/cancel`
* **설명**: 특정 작업 1건을 취소합니다. 대기 중이면 바로 빼고, 실행 중이면 중지를 요청합니다(워커가 확인한 시점에 멈춤).
* **권한**: `@admin_required`
* **쿼리 또는 Form 파라미터**:
  * `task_id` (string, 필수): 취소할 작업의 `key` 값. 이름은 `task_id`지만 숫자 DB ID가 아니라 `library_scan_general_12` 같은 `task_key`를 전달합니다.
* **응답 코드**:
  * `200`: 대기 작업 취소 완료 또는 실행 중 작업에 중지 요청 완료 (`message`로 구분)
  * `400`: `task_id` 누락
  * `404`: 해당 작업을 찾지 못함

---

## 🔔 10.5 알림센터 & 문제 카드 API (`notifications` / `problems`)

설계: [plan_unified_notification_queue.md](plan_unified_notification_queue.md). 알림 목록 자체는 `/api/system/status`의 `notifications[]`로 내려간다.
재스캔은 별도 API 없이 기존 `/api/media/libraries/<id>/scan`, `/scan-path`, `/api/media/books/scan-batch`를 쓴다.
플러그인 문제 카드의 조치 버튼은 기존 `/api/media/context-menu/book/plugins/action`(`context.source = "problem_card"`)을 쓴다.

### `[POST]` `/api/notifications/seen`
* **설명**: 알림을 닫은 시각을 사용자별로 기록한다(`NOTIFICATIONS_LAST_SEEN_MS`). 이 시각 이후에 바뀐 항목만 `read: false`.
* **권한**: 로그인 사용자 · **응답**: `{"success": true, "seen_ms": 1790900000000}`

### `[POST]` `/api/notifications/clear`
* **설명**: [지우기]. 최근 완료 항목을 이 사용자에게서 숨기고(`NOTIFICATIONS_CLEARED_MS`, 기록은 유지), 관리자면 참고(notice) 문제 카드를 일괄 음소거한다. 진행 중·조치 필요 항목은 건드리지 않는다.
* **권한**: 로그인 사용자 (카드 음소거는 관리자일 때만, 공용 상태라 모든 관리자에게 적용)
* **응답**: `{"success": true, "previous_cleared_ms": 0, "cleared_ms": 1790901054882, "muted_group_keys": ["cover_missing|general|80"]}`

### `[POST]` `/api/notifications/clear/undo`
* **설명**: [지우기] 되돌리기. 직전 `cleared_ms`로 돌리고 그때 음소거한 카드를 해제한다(해제는 관리자만).
* **권한**: 로그인 사용자
* **요청 본문(JSON)**: `{"previous_cleared_ms": 0, "muted_group_keys": ["cover_missing|general|80"]}` · 잘못된 값이면 400

### `[GET]` `/api/problems/card`
* **설명**: 카드 하나와 시리즈별 줄 목록 (`N권 전체 / M권 중 N권`, 재스캔용 `scan_path`).
* **권한**: `@admin_required` · **쿼리**: `group_key`(필수, `code|db_type|library_id`), `offset`, `limit`(최대 200) · 해결된 카드면 404 `{"resolved": true}`

### `[GET]` `/api/problems/card/items`
* **설명**: 카드(또는 그 안 시리즈 한 줄)의 도서 목록 페이지. 플러그인 카드면 행별 `detail`, `plugin_action`이 붙는다.
* **권한**: `@admin_required` · **쿼리**: `group_key`, `series_key`(선택, `library_id|series_name`), `offset`, `limit`

### `[POST]` `/api/problems/card/mute`
* **설명**: [알고 있음]. 지금 개수까지 숨기고 대상이 늘어나면 다시 보인다. `{"unmute": true}`면 해제.
* **권한**: `@admin_required` · **요청 본문**: `{"group_key": "..."}`

### `[POST]` `/api/problems/card/confirm-trash`
* **설명**: `mass_missing` 카드에서 지금도 파일이 없거나 카테고리 경로 밖으로 빠진 도서만 휴지통으로 옮긴다. 카테고리 루트에 접근할 수 없으면 409로 거절한다.
* **권한**: `@admin_required` · **요청 본문**: `{"group_key": "mass_missing|general|80"}`

### `[POST]` `/api/problems/card/resolve`
* **설명**: [해결됨]. 사용자 신고(`user_report`)처럼 스캐너가 자동 해제할 근거가 없는 카드의 열린 행을 모두 해결 처리한다. 그 밖의 카드(스캐너·플러그인)는 400.
* **권한**: `@admin_required` · **요청 본문**: `{"group_key": "user_report|general|80"}` · **응답**: `{"success": true, "resolved": 1}`

### `[GET]` `/api/problems/diagnose`
* **설명**: 도서 1권 [진단] — DB 기록 → 카테고리/마운트 → 파일 존재 → 파일 형식(zip 계열·PDF 머리말) 체크리스트와 결론·권장 조치. 읽기만 한다. 파일 시스템 점검은 15초 제한(넘으면 `remote_slow`). MCP `diagnose_book`과 같은 결과.
* **권한**: `@admin_required` · **쿼리**: `type`(`general`/`adult`), `book_id` · 그 밖의 type이나 잘못된 id는 400
* **응답 예시**:
  ```json
  {
    "success": true,
    "book": {"id": 3, "title": "...", "file_path": "...", "library": "만화", "is_deleted": false, "deleted_at": ""},
    "checks": [
      {"id": "db", "status": "ok", "key": "diagnose.check.db.ok", "vars": {}},
      {"id": "remote", "status": "ok", "key": "diagnose.check.remote.ok", "vars": {}},
      {"id": "file", "status": "fail", "key": "diagnose.check.file.missing", "vars": {"path": "..."}}
    ],
    "conclusion": {"key": "diagnose.result.file_moved", "vars": {}},
    "actions": [{"id": "rescan_path", "library_id": 80, "scan_path": "원피스"}],
    "problems": []
  }
  ```

### `[POST]` `/api/problems/user-report`
* **설명**: [관리자에게 알리기]. 뷰어 오류 자리에서 보낸 신고를 `user_report` 문제(참고)로 기록한다. 같은 도서 재신고는 횟수만 증가.
* **권한**: 로그인 사용자 — 본인이 볼 수 있는 도서만(카테고리 권한·성인 권한), 사용자당 1시간 30건(초과 429)
* **요청 본문(JSON)**: `{"type": "general", "book_id": 2, "where": "viewer", "message": "Failed to load image", "format": "zip"}`
* **응답**: `{"success": true, "book_id": 2, "title": "..."}` · 볼 수 없는 도서 404

### `[POST]` `/api/client-log`
* **설명**: 뷰어 진단 로그(3.2.3). 관리자가 켜 둔 동안만 `logs/client_diag.log`에 한 줄씩 쓴다. 꺼져 있으면 `204`, 아무것도 쓰지 않는다.
* **권한**: 로그인 사용자 — 사용자당 분당 240줄(넘으면 버리고 다음 창에 `dropped=N` 한 줄)
* **요청 본문(JSON)**: `{"tag": "txt-diag", "message": "{...}"}` 또는 `{"lines": [{"tag": "...", "message": "..."}]}`(최대 20줄). 줄바꿈은 공백으로, 메시지는 4000자까지
* **응답**: `{"success": true, "written": 2}` · 꺼짐 `204`

### `[GET]` `/api/client-log/state`
* **설명**: 뷰어가 진단 값을 보내야 하는지. 서버 시계 기준 남은 시간을 준다.
* **권한**: 로그인 사용자
* **응답**: `{"success": true, "enabled": true, "remaining_sec": 3540}`

### `[GET]` / `[POST]` `/api/admin/client-diag`
* **설명**: 뷰어 진단 로그 스위치. 설정 키 `CLIENT_DIAG_UNTIL`(만료 시각)은 이 경로와 MCP `set_client_diag`로만 바꾼다(`/api/media/settings`는 `400`).
* **권한**: 관리자
* **요청 본문(JSON, POST)**: `{"hours": 1 | 24 | 168}` 켜기, `{"off": true}` 끄기. 그 밖의 시간은 `400`
* **응답**: `{"success": true, "enabled": true, "until": 1795000000, "remaining_sec": 86400, "file": "logs/client_diag.log"}`

---

## 📖 11. 뷰어 스트리밍 & 보조 API (`stream` / `library`)

### `[GET]` `/api/media/txt`
* **설명**: TXT 도서의 본문 전체를 UTF-8 일반 텍스트(`text/plain; charset=utf-8`)로 반환합니다. JSON이 아니며 나눠 받는 파라미터는 없습니다.
* **쿼리 파라미터**: `book_id` (integer, 필수), `db_type` (string, 선택, 기본값: `general`)

---

### `[GET]` `/api/media/epub/meta`, `/api/media/epub/chapter`, `/api/media/epub-image`
* **설명**: EPUB 전자책의 목차(TOC)/CFI 메타, 개별 장(Chapter) HTML 및 내장 이미지를 부분 서빙합니다.
* **쿼리 파라미터**: 공통 `book_id`(필수), `db_type`(선택, 기본값 `general`)
  * `epub/meta` → `{title, total_chapters, toc, spine_itemrefs}`
  * `epub/chapter`: `chapter_idx`(0부터, 기본 `0`) → `{chapter_idx, title, content, total_chapters}`
  * `epub-image`: `path`(필수, 챕터 본문의 이미지 주소에 들어 있는 값) → 이미지
* **여러 챕터**: `[GET]` `/api/media/epub/chapters?chapter_idx=3,4,5`는 최대 40개를 한 번에 반환합니다(`{success, chapters}`).

---

### `[GET]` `/api/media/pdf`
* **설명**: PDF 도서의 바이너리 문서 스트림 또는 렌더링용 바이트 버퍼를 서빙합니다. `Range` 요청(206)을 지원합니다.
* **쿼리 파라미터**: `book_id` (필수), `db_type` (선택, 기본값: `general`)

---

### `[GET]` `/covers/<path:filename>`
* **설명**: 추출된 도서 표지 이미지 파일 또는 고유 커버 썸네일을 보안 검증 후 정적 서빙합니다.

---

### `[POST]` `/api/media/unread`
* **설명**: 해당 도서의 독서 진척도(`user_progress`) 및 읽기 기록을 '안읽음' 상태로 초기화합니다.
* **요청 본문 (JSON)**: `{"db_type": "general", "book_id": 105, "scope": "book"}`
  * `book_id`는 필수입니다. `scope`가 `series`이면 `series_name`과 `library_id`도 필요하고, 그 시리즈 전체를 초기화합니다.
* **응답**: `{"success": true, "affected_count": 1, "scope": "book"}`

### `[POST]` `/api/media/read`
* **설명**: 읽음(완독)으로 표시합니다. 본문과 응답은 `unread`와 같습니다. 영상 강좌는 지원하지 않습니다(400).

### `[POST]` `/api/media/series/complete`
* **설명**: 고른 도서를 한 번에 완독 처리합니다. 본문 `{"db_type": "general", "book_ids": [1, 2]}`, 오디오북은 `{"db_type": "audiobook", "audiobook_id": 7, "track_ids": []}`. 응답 `{success, updated_count}`.

---

## 🗂️ 12. 컬렉션(사용자 정의 모음) API (`collections`)

* **인증**: 세션 로그인 필요 (`session['user_id']`). 컬렉션은 계정별로 완전히 분리되며, 다른 사용자의 컬렉션에는 접근할 수 없습니다.
* **경로 프리픽스**: 다른 모듈과 달리 `/api/media/`가 아닌 `/api/v1/collections`를 사용합니다.

### `[GET]` `/api/v1/collections`
* **설명**: 현재 로그인한 사용자가 소유한 컬렉션 목록을 조회합니다. 각 컬렉션에 담긴 아이템 개수(`item_count`)가 함께 집계되어 반환됩니다.
* **쿼리 스트링**:
  * `db_type` (string, 선택): 조회 스코프 (`general` / `adult` / `audiobook` / `video`, 기본값 `general`)
* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "collections": [
      {
        "id": 3,
        "user_id": 1,
        "name": "다시 볼 만화",
        "description": "재독 예정작 모음",
        "color": "#7c3aed",
        "cover_image": null,
        "created_at": "2026-08-10 09:12:00",
        "item_count": 12
      }
    ]
  }
  ```
* **오류 응답**: 미로그인 시 `401` (`{"error": "로그인이 필요합니다."}`)

---

### `[GET]` `/api/v1/collections/<int:collection_id>`
* **설명**: 특정 컬렉션의 상세 정보와 담겨 있는 아이템(도서/시리즈/오디오북/비디오) 목록을 조회합니다. 본인 소유 컬렉션이 아니면 조회할 수 없습니다.
* **쿼리 스트링**:
  * `db_type` (string, 선택): 조회 스코프 (`general` / `adult` / `audiobook` / `video`, 기본값 `general`)
* **비고**: `items[]`의 각 항목은 담긴 대상 종류에 따라 `type`이 `series` / `book` / `audiobook` / `video` 중 하나로 채워지며, 시리즈 항목은 대표 표지(`cover_image`)와 권수(`book_count`)가 함께 계산되어 내려갑니다. 카테고리 권한이 없는 항목은 빠지고, 시리즈 권수도 볼 수 있는 책만 셉니다(3.3.7부터).
* **응답 예시 (200 OK)**:
  ```json
  {
    "success": true,
    "collection": {
      "id": 3,
      "user_id": 1,
      "name": "다시 볼 만화",
      "description": "재독 예정작 모음",
      "color": "#7c3aed",
      "cover_image": null,
      "created_at": "2026-08-10 09:12:00",
      "items": [
        {
          "id": 15,
          "collection_id": 3,
          "series_name": "나 혼자만 레벨업",
          "book_id": null,
          "audiobook_id": null,
          "video_id": null,
          "title": "나 혼자만 레벨업",
          "type": "series",
          "book_count": 8,
          "cover_image": "/covers/1/cover_l1.jpg",
          "file_format": "zip"
        },
        {
          "id": 16,
          "collection_id": 3,
          "series_name": null,
          "book_id": 42,
          "audiobook_id": null,
          "video_id": null,
          "title": "단행본 제목",
          "type": "book",
          "cover_image": "/covers/1/cover_42.jpg",
          "file_format": "zip"
        }
      ]
    }
  }
  ```
* **오류 응답**: 미로그인 시 `401`, 존재하지 않거나 접근 권한이 없는 컬렉션은 `400` (`{"error": "컬렉션을 찾을 수 없거나 접근 권한이 없습니다."}`)

---

### 그 외 컬렉션 관리 엔드포인트
목록/상세 조회 외에 컬렉션 자체를 관리하는 엔드포인트도 같은 블루프린트에 이미 구현되어 있습니다 (동일하게 세션 로그인 필요). 생성·수정·삭제와 항목 API도 DB 스코프를 `db_type` 쿼리로 받습니다:
* `POST /api/v1/collections`: 컬렉션 생성 (`name`, `description`, `color`)
* `PUT /api/v1/collections/<int:collection_id>`: 컬렉션 이름/설명/색상 수정
* `DELETE /api/v1/collections/<int:collection_id>`: 컬렉션 삭제 (담긴 아이템도 함께 삭제)
* `POST /api/v1/collections/<int:collection_id>/items`: 아이템 추가 (`book_id` / `series_name` / `audiobook_id` / `video_id` 중 하나). 응답 `{success, item_id}`
* `POST /api/v1/collections/<int:collection_id>/items/by-author`: 작가의 모든 작품 추가 (`author_key`). 응답 `{success, added_count, skipped_count}`
* `DELETE /api/v1/collections/<int:collection_id>/items/<int:item_id>`: 아이템 제거

---

## 🔎 13. 그 밖의 앱·플러그인용 API

별도 표시가 없으면 로그인만 필요하고, `type`(기본값 `general`)으로 DB를 고릅니다.

### 목록과 탐색
| 메서드 · 경로 | 파라미터 | 응답과 설명 |
| :--- | :--- | :--- |
| `GET /api/media/search/overlay` | `q`, `library_id` | `{series, episode, topic}`. 같은 검색어를 시리즈명·별칭 / 회차 제목 / 장르·태그로 나눠 각각 최대 30건 |
| `GET /api/media/list/jump` | `char`(필수, 초성·영문 대문자·`#`), `limit`, `sort`와 `/list`의 필터 | `{found, index, page, offset_in_page, total}`. 그 글자로 시작하는 첫 항목 위치. `limit`은 목록을 부를 때와 같은 값을 줍니다 |
| `GET /api/media/list-totals` | `library_id`, `search`, `genres`, `tags`, `filter_mode`, `read_filter` | `{total_series_count, total_book_count}` |
| `GET /api/media/all-list` | `library_id` | `{series}`. 페이지를 나누지 않으므로 큰 카테고리에서는 `/list`를 쓰십시오 |
| `GET /api/media/genres`, `/api/media/tags` | `library_id` | `{genres}`, `{tags}`. 권한 있는 카테고리의 값만(3.3.7부터) |
| `GET /api/media/history` | - | `{books}`. 최근 읽은 도서(기본 30건, 설정 `RECENT_BOOKS_LIMIT`으로 1~100) |
| `GET /api/media/recently-added` | - | `{books}`. 신규 추가 도서 |

### 도서 한 권
| 메서드 · 경로 | 파라미터 | 응답과 설명 |
| :--- | :--- | :--- |
| `GET /api/media/books/<book_id>/reader-info` | - | `{book: {id, title, series_name, series_alias, file_format, total_pages, pages_read, …}}`. 책 번호만으로 `openReader()`를 부를 때 씁니다. 카테고리 권한이 없으면 404(3.3.7부터) |
| `GET /api/media/books/<book_id>/info` | - | `{total_pages, cover_image}`. 카테고리 권한이 없으면 404(3.3.7부터, `/app-opds`의 같은 API도 동일) |
| `GET /api/media/next-book` | `book_id`(필수) | `{next_book}`. 같은 폴더의 다음 권. 없거나 카테고리 권한이 없으면(3.3.7부터) `null` |
| `GET /api/media/books/<book_id>/download` | - | EPUB·PDF·TXT 원본 파일. 그 밖의 형식은 400, 다운로드 권한이 없거나 열람 등급을 넘으면 403, 카테고리 권한이 없으면 404(3.3.7부터) |
| `GET /api/media/books/<book_id>/epaper` | - | 내 설정의 "웹 받기 기기"에 맞춘 EPUB(일반 도서관만). 기기 미설정 409, 변환 중 503(`Retry-After`), 변환 불가 422. 자세한 내용은 [device-api.md](./device-api.md) |
| `POST/PATCH /api/media/author/favorite` | form `author_key`(필수), `is_favorite` | 그 작가의 모든 작품을 즐겨찾기 등록/해제 |

### `[GET]` `/api/media/progress-state`
* **설명**: 저장된 읽기 위치를 반환합니다. 다른 기기에서 이어 읽을 때 씁니다.
* **쿼리 파라미터**: `book_id`(필수), `db_type`(선택, 기본값 `general`)
* **응답**: `{"success": true, "state": {"total_pages": 100, "pages_read": 42, "last_read_at": "...", "epub_session": {"cfi", "href", "index", "percent", "fingerprint", "updatedAt"}}}`. EPUB의 `pages_read`는 퍼센트(0~100)입니다.

### 책갈피와 주석
로그인한 사용자 본인의 것만 다룹니다.
* `GET /api/v1/books/<book_id>/bookmarks` → `{bookmarks}`
* `POST /api/v1/books/<book_id>/bookmarks` — 본문 `{format, chapter_idx, percent, label}` → `{bookmark_id}`
* `DELETE /api/v1/bookmarks/<bookmark_id>`
* `GET /api/v1/books/<book_id>/annotations` → `{annotations}`
* `POST /api/v1/books/<book_id>/annotations` — 본문 `{format, chapter_idx, start_offset, end_offset, quote, prefix, suffix, color, note}` → `{annotation_id}`
* `PUT /api/v1/annotations/<annotation_id>` — 본문 `{color, note}` / `DELETE` 같은 경로

### 오디오북과 음악
목록과 상세는 `/api/media/list?type=audiobook`, `/api/media/detail?type=audiobook`을 씁니다. `aid`는 오디오북 ID, `tid`는 트랙 ID입니다.
* `GET /api/media/audiobooks/<aid>/tracks/<tid>/stream` — 오디오. `Range` 지원, 일부 형식은 변환해서 보냅니다
* `GET /api/media/audiobooks/<aid>/tracks/<tid>/transcode-status` → `{needs_transcode}`
* `GET /api/media/audiobooks/<aid>/cover`, `/tracks/<tid>/cover` — 표지. 곡 표지가 없으면 앨범 표지
* `GET /api/media/audiobooks/<aid>/tracks/<tid>/lyrics` → `{source, synced, lines: [{t, text}]}`
* `GET /api/media/audiobooks/<aid>/progress` → `{progress}`
* `POST` 같은 경로 — 본문 `{current_track_id, current_time, playback_rate, is_completed}` → `{track_id, track_progress_pct, track_is_completed, completed_track_count}`

### 영상 강좌
* `GET /api/media/videos?library_id=<id>`(필수) → `{videos: [{id, title, poster, total_episodes, total_duration, is_favorite}]}`
* `GET /api/media/videos/<vid>` → `{meta, episodes}`
* `GET /api/media/videos/<vid>/cover`
* `GET /api/media/videos/<vid>/episodes/<eid>/stream` — 영상. 브라우저에 따라 변환본이나 HLS로 응답할 수 있습니다
* `GET /api/media/videos/<vid>/episodes/<eid>/subtitle` — SMI·SRT 자막을 WebVTT로 변환
* `GET` / `POST /api/media/videos/<vid>/progress` — 본문 `{current_episode_id, current_time, playback_rate, is_completed}` → `{episode_id, episode_progress_pct, episode_is_completed}`

### 듣기(TTS)
DB 스코프 이름은 `db_type`입니다.
* `GET /listen?book_id=<id>&db_type=general` — 듣기 화면
* `GET /api/media/tts/position?book_id=<id>` → `{state, server_now_ms}` / `POST` 같은 경로 → `{updated_ms}`
* `POST /api/media/tts/pregen` — 서버에서 음성 미리 만들기. 기능이 꺼져 있으면 403, 대기 한도를 넘으면 429
* `GET /api/media/tts/pregen/status?book_id=<id>` → `{enabled, job}`
* `DELETE /api/media/tts/pregen/<job_id>?db_type=general` — 취소 → `{cancelled}`

### 플러그인 화면
| 메서드 · 경로 | 파라미터 | 응답과 설명 |
| :--- | :--- | :--- |
| `GET /api/media/dashboard/widgets` | `type` | `{widgets: [{id, name, title, subtitle, provider, icon, limit, all_desk_tab}]}`. 켜져 있는 대시보드 위젯 |
| `GET /api/media/home-layout` | `type` | 사용자가 정한 홈 화면 위젯 배치. 배치 모드가 꺼져 있으면 위젯 목록 없이 `mode`만 |
| `GET /api/media/plugins/<plugin_id>/detail-ui` | - | `{plugin_id, bundle}`. `detail_view`를 선언한 플러그인의 상세 화면 번들 |
| `GET /api/media/rating-widget` | `series_name`, `library_id`, `book_id`, `author`, `isbn` | 별점 플러그인의 응답. 켜진 별점 플러그인이 없으면 404 |
| `POST /api/media/rating-widget/submit` | JSON: 위 항목 + `rating`(0.5~5, 0.5 단위로 반올림) | 별점 제출 |
| `POST /api/media/plugins/update-eligibility` | JSON `current_version`, `github_version` | `{can_update, reason}` |
| `GET /callback` | `code`, `state`(`<plugin_id>:<nonce>`), `error` | 외부 서비스 OAuth 콜백(관리자). 플러그인의 `handle_oauth_callback()`에 넘깁니다. nonce 검증은 플러그인 책임입니다 |

### 상태 확인
* `GET /health` → `{status, service}`. 인증이 없어 헬스체크에 씁니다.
* `GET /api/media/about` → `{version, github_version, update, github_url}`
* `GET /api/i18n/languages` → `{languages}`. 인증이 없습니다.

---

## 🛠️ 14. 그 밖의 관리자 API

모두 관리자 전용이며 아니면 403입니다.

| 메서드 · 경로 | 파라미터 | 설명 |
| :--- | :--- | :--- |
| `GET /api/admin/users` | - | 사용자 목록 `{users}` |
| `POST /api/admin/users` | JSON `username`, `password`(4자 이상), `role`(기본 `user`), `has_adult_access`, `has_audiobook_access`, `has_video_access`, `has_download_access` | 사용자 추가. **`has_*`를 빼면 모두 허용입니다**(성인 포함). 이름 중복은 409 |
| `DELETE /api/admin/users/<id>` | - | 사용자 삭제. 자기 자신과 마지막 관리자는 400 |
| `PUT /api/admin/users/<id>/password` | JSON `new_password`, `current_password`(대상이 관리자일 때 필수) | 비밀번호 재설정. 일반 사용자는 다음 로그인 때 변경해야 합니다 |
| `POST /api/media/libraries/<id>/schedule` | form `type`, `cron_schedule`, `vfs_refresh_before_scan`, `rclone_rc_url` | 자동 스캔 주기 저장 |
| `POST /api/media/libraries/<id>/schedule-enabled` | form `type`, `enabled` | 주기는 두고 자동 실행만 켜고 끔 |
| `POST /api/media/libraries/<id>/lazy-scan` | form `type`(영상 제외) | 표지·쪽수 등이 빠진 도서만 보완 |
| `POST /api/media/books/lazy-scan` | JSON `type`과 `book_ids`(최대 500) 또는 `series_name` + `library_id` | 고른 도서만 보완. 이미 실행·대기 중이면 409 |
| `POST /api/media/books/<id>/scan` | form `type` | 도서 한 권 즉시 재스캔 `{message, cover_image}` |
| `GET /api/media/scan-history` | - | 최근 스캔 이력 최대 20건 `{history}` |
| `GET /api/media/libraries/<id>/reports` | `type` | 스캔 오류 보고서 목록 |
| `GET /api/media/libraries/reports/view` | `file` | 보고서 내용 |
| `GET /api/media/card-info` | `type`, `book_id` 또는 `series_name` + `library_id` | `{title, physical_path, book_count, total_size, formats, added_at}` |
| `GET /api/media/books/search-metadata` | `type`, `query`, `source`(플러그인 ID) | 메타데이터 후보 검색 `{results}` |
| `GET /api/media/metadata/plugins` | - | 검색에 쓸 수 있는 메타데이터 플러그인 |
| `GET /api/media/metadata/plugins/samples` | - | 샘플 플러그인 목록 `{samples}` |
| `POST /api/media/metadata/plugins/install-from-sample` | JSON `plugin_id` | 샘플 설치 |
| `POST /api/media/metadata/plugins/sample-update` | JSON `plugin_id` | 설치된 플러그인을 샘플 판으로 갱신 |
| `GET /api/media/update-check` | - | `{current, latest, can_update}` |
| `GET /api/system/db-pool-status` | - | DB 연결 풀 상태 `{pools}` |

---

## 15. 문서에 넣지 않은 내부용 엔드포인트

아래는 BookOasis 화면이 스스로 쓰는 것이라 예고 없이 바뀌거나 없어질 수 있습니다. 외부 앱과 플러그인은 쓰지 마십시오.

`/experimental/*`, `/api/gdrive-copy/*`, `/api/gdrive-view-copy/*`, `/api/category/test-gdrive-links`, `/api/admin/series-table*`, `/api/media/browse-paths`, `/api/media/settings*`, `/api/dashboard/*`, `/api/media/cache/stats`, `/api/media/fonts`, `/api/media/preload-next-book`, `/api/media/meta/recommend`, `/api/media/books/<book_id>/cover-align`, `/api/media/videos/check-vaapi`, `/api/media/videos/<vid>/episodes/<eid>/hls-segment/*`, `/api/media/tts/audio/*`, `/api/media/tts/pregen/admin-status`, `/tts/*`, `/covers/fallback`, 화면 주소 `/`, `/media-library`, `/tv`, `/logout`
