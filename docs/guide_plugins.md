# 🧩 플러그인 개발 가이드 (Metadata Plugin Guide)

이 문서는 BookOasis 미디어 서버에서 코어 수정 없이 메타데이터/대시보드 플러그인을 추가하는 최신 규격을 설명합니다.

> 주의: 이 문서는 `plugins/metadata/` 외부 연동 플러그인 가이드입니다. 스캐너 로컬 파서 개발은 [스캐너 파서 개발 가이드](./guide_scanner_parser.md)를 따르십시오.

> 참고: 화면 우측 하단 등에 캐릭터를 띄워두고 LLM과 채팅하며 도서를 추천받는 "오버레이 마스코트" 유형 플러그인은 이 문서의 계약 위에 [오버레이 마스코트 플러그인 가이드](./guide_overlay_mascot_plugin.md)를 추가로 참고하십시오.

---

## 1. 핵심 원칙 (중요)

- 코어는 플러그인 고유 이름, 고유 라우트, 내부 함수명을 알지 않습니다.
- 코어는 공통 계약만 사용합니다.
- 플러그인 확장은 플러그인 디렉토리 내부 코드/리소스만으로 끝나야 합니다.

즉, "메인은 이제 플러그인에 관여하지 않는다"가 설계 목표입니다.

### 라이선스 및 문서화 원칙

- BookOasis 코어는 [AGPLv3](../LICENSE)입니다. 유료/비공개(closed-source) 플러그인 배포는 지원하지 않습니다 — 지금의 플러그인 구조(코어 베이스 클래스를 상속해 같은 프로세스에서 직접 연동)는 AGPL이 요구하는 개방성과 정면으로 배치되고, 무엇보다 BookOasis의 개발 철학 자체가 이를 원하지 않습니다. 플러그인도 코어와 마찬가지로 오픈소스로 공개하는 것을 전제로 합니다.
- **"문서화 되지 않은 기능은 죽은 기능이다"** — BookOasis의 개발 철학입니다. 플러그인도 예외가 아니며, 플러그인 폴더 안에 `README.md`와 필요한 가이드 문서를 별도로 두는 것을 강력 권고합니다. 문서 없는 기능은 다른 개발자도, 시간이 지난 뒤의 자기 자신도 존재를 알 수 없어 사실상 없는 기능과 같습니다.

### 호환성 매트릭스 (코어 ↔ 플러그인 계약)

| 코어 버전 범위 | 필수 계약 | 선택 계약 | 비고 |
| :--- | :--- | :--- | :--- |
| 1.0.0 ~ 1.0.4 | `search`, `apply` | `dashboard_widget`, `get_dashboard_data` | 폴더 기반/단일 파일 모두 허용 |
| 1.0.5 ~ 1.0.6 | `search`, `apply` | `get_context_menu_items`, `run_context_menu_action`, `update_manifest` | 컨텍스트 메뉴/샘플 업데이트 지원 |
| 1.0.7 | `search`, `apply` | `on_scan_new_books_detected`, `dispatch_webhook`, `update_manifest` | 표준 이벤트 웹훅(`book.new/read/finish`) 병행 운영 권장 |
| 1.0.8 | `search`, `apply` | `detail_sidebar_widget`, `get_detail_sidebar_data` | 도서 상세 페이지 사이드바("이 작가의 다른 도서" 등) 위젯 계약 추가 |
| 1.0.9 | `search`, `apply` | `home_widget` | 사용자가 "홈 화면 플러그인 배치 모드"를 켰을 때만 노출되는 실제 홈 대시보드 위젯 계약 추가 (§5-1) |
| 1.1.0 | `search`, `apply` | `detail_view` | 도서 상세 페이지 본문 전체를 대체하는 커스텀 화면 계약 추가 (세션별 단일 슬롯) |
| 1.1.1 | `search`, `apply` | `dashboard.html`/`dashboard.css`/`dashboard.js` | `home_widget`에 커스텀 CSS/이미지 허용 - 위젯별 Shadow DOM 격리 렌더링 (§5-1) |
| 1.1.2 (BookOasis 2.8.4+) | `search`, `apply` | `report_problem`, `resolve_problem` | 관리자 알림에 문제 카드 올리기/해결 - 베이스 클래스 헬퍼, 추가만 하는 계약 (아래 "관리자 알림 문제 카드") |
| 1.1.3 (BookOasis 2.8.4+) | `search`, `apply` | `lookup_music_album` | 음악 카테고리에서 album.yaml이 없는 앨범의 정보 조회 - 코어가 백그라운드로 부르는 추가 계약 (아래 "음악 앨범 정보 조회") |
| 1.1.4 (BookOasis 2.9.4+) | `search`, `apply` | `home_widget.frame` | `'none'`이면 홈 위젯의 제목줄 없이 내용만 표시 - 배너형 위젯용, 추가만 하는 필드 (§5-1 "테두리") |
| 1.1.5+ (현재, BookOasis 3.0.0+) | `search`, `apply` | CSS `--app-fs-*` / `--app-fw-*` / `--app-lh-*` / `--app-space-*` | 글자·여백 단계 CSS 토큰 추가 - 추가만 하는 변수 (아래 "글자·여백 단계 토큰") |

호환성 원칙:

- 코어는 **필수 계약**만 보장합니다.
- 선택 계약은 코어 버전에 따라 미지원일 수 있으므로, 플러그인 내부에서 기능 감지(fallback) 처리하는 것을 권장합니다.

### 플러그인 ID 네이밍 규칙 (충돌 회피 철학)

BookOasis 플러그인 생태계는 **중앙 승인/발급 기관이 없는 완전 자율 생태계**를 지향합니다. Jellyfin처럼 서버가 GUID를 발급해주는 방식은 채택하지 않습니다 — 개발자가 등록 절차 없이 자유롭게 플러그인을 만들고 배포할 수 있어야 한다는 게 우선 원칙입니다.

다만 두 개발자가 우연히 같은 `id`를 고르면 충돌(설정 키/라우트/DB 저장 위치가 겹침)이 발생할 수 있습니다. 이를 막기 위해 **자기 자신이 이미 소유권을 증명할 수 있는 문자열을 네임스페이스 접두사로 자율적으로 붙일 것**을 권장합니다.

- 권장 형식: `<개발자 네임스페이스>.<플러그인 이름>` (예: `leeyj.spotify_mood`, GitHub 아이디나 개인 도메인처럼 이미 본인만 쓸 수 있음이 자연히 보장되는 문자열)
- 이 접두사는 npm/pip 패키지명과 같은 신뢰 모델입니다 — 중앙이 발급/검증하지 않고, 개발자가 스스로 이미 유일함을 증명 가능한 이름을 골라 쓰는 방식입니다.
- 화면에 보이는 `name`(표시 이름)은 자유롭게 중복되어도 무방합니다. 실제 식별/충돌 방지는 오직 `id`로만 이뤄집니다.
- 충돌 감지는 **설치 시점에 로컬에서** 이뤄집니다 — 이미 같은 `id`의 플러그인이 존재하면 설치를 막고 경고를 표시할 뿐, 어떤 서버도 `id` 발급을 중앙에서 승인하거나 거부하지 않습니다.

---

## 2. 디렉토리 구조 규격

권장 방식은 폴더 기반입니다.

```text
plugins/metadata/
  my_plugin/
    __init__.py
    my_plugin.py
    VERSION            # 필수: 자동 업데이트 지원 대상 버전 파일
    index.html         # 카테고리 풀페이지 뷰 UI 템플릿
    style.css          # 카테고리 풀페이지 뷰 CSS
    script.js          # 카테고리 풀페이지 뷰 JS
    settings.html      # 선택: 환경설정 탭 전용 커스텀 폼 UI (미작성 시 config_schema 사용)
    settings.css       # 선택: 환경설정 커스텀 폼 CSS
    settings.js        # 선택: 환경설정 커스텀 폼 JS
    requirements.txt   # 선택: 플러그인 전용 파이썬 외부 라이브러리 자동 설치 목록
```

### 🔒 보안 및 디렉토리 접근 제약 사항 (Strict Security Protections)

북오아시스 미디어 서버는 서버 및 시스템 안전성을 보장하기 위해 플러그인에 다음과 같은 **강력한 런타임 보안 제약 장치**를 적용합니다.

1. **상위 디렉토리 이탈 차단 (Path Traversal Protection)**:
   - 플러그인 UI 번들 서빙 및 정적 자원 로딩 시 `../` 또는 `..\`를 포함한 상위 디렉토리 이탈 시도가 감지되면 백엔드 `MetadataFactory`가 즉시 `SecurityError` 예외를 발생시키고 로딩을 거부합니다.
   - 모든 템플릿 자원은 해당 플러그인의 루트 디렉토리 `plugins/metadata/{plugin_id}/` 내부로 엄격히 제한됩니다.
2. **외부 심볼릭 링크 접근 차단 (Symlink Restriction)**:
   - 플러그인 폴더 외부의 시스템 중요 파일(예: `/etc/passwd`, 시스템 파일 등)을 가리키는 외부 심볼릭 링크 파일은 런타임 검증에 의해 접근이 차단됩니다.
3. **독립 패키지 격리 및 코어 최우선 보호 (Package Isolation)**:
   - `requirements.txt`로 설치되는 외부 패키지는 해당 플러그인 전용 `libs/` 폴더에 격리 설치되며, 북오아시스 코어 주요 라이브러리(`Flask`, `pypdfium2`, `Pillow` 등)의 버전을 덮어쓰거나 오염시키는 행위는 코어 보호 엔진에 의해 자동 차단됩니다.
4. **HTML5 풀 태그 지원 및 동적 데이터 XSS 방어 규칙**:
   - 카테고리 뷰 UI(`index.html`)에서는 `<canvas>`, `<svg>`, `<table>`, `<form>`, `<input>`, `<button>` 등 모든 HTML5 태그와 커스텀 CSS/JS가 100% 허용됩니다.
   - 단, 외부 3rd-party API나 사용자 입력값을 뷰포트에 동적 삽입할 경우 `textContent`나 안전한 에스케이프 기능을 사용하여 XSS 공격이 발생하지 않도록 개발자가 방어 코드를 작성해야 합니다.
5. **서브프로세스 실행 차단 (Process-Spawn Protection, 기본값)**:
   - 플러그인 파이썬 코드가 `import subprocess`, `os.system()`, `os.popen()`, `os.exec*`/`os.spawn*` 등 외부 프로세스를 새로 띄우는 호출을 포함하면, `MetadataFactory`가 로드 전 정적 검사에서 이를 발견해 `SecurityError`로 로딩 자체를 거부합니다(기본 동작).
   - 이 검사는 `plugins/metadata/{plugin_id}/` 아래 플러그인 작성자 코드에만 적용되며, `requirements.txt`로 설치된 `libs/` 하위 서드파티 패키지나 북오아시스 코어(ffmpeg/rclone 등)는 대상이 아닙니다.
   - 정적 검사는 `import subprocess`처럼 정직하게 작성된 형태만 잡습니다. `getattr(os, 'sy'+'stem')`처럼 탐지를 작정하고 우회하는 코드까지 막는 샌드박스는 아닙니다.
   - 정말 서브프로세스가 필요한 플러그인이라면, 관리자가 `.env`에 `ALLOW_PLUGIN_SUBPROCESS=true`를 명시적으로 설정한 경우에만 로드가 허용됩니다. 이 경우에도 어떤 플러그인이 어떤 호출을 썼는지는 `logs/plugin_subprocess_allowed.log`에만 기록되고 대시보드 등에는 노출되지 않습니다 — 신뢰할 수 있는 플러그인에만, 관리자 본인의 판단으로 켜는 옵트인 기능입니다.

### 🎨 듀얼 UI (Dual-UI) 서빙 아키텍처

BookOasis 플러그인은 화면 목적에 따라 2가지 독립된 UI 번들을 분리 서빙합니다.

1. **카테고리 레벨 풀페이지 UI (`index.html`, `style.css`, `script.js`)**:
   - 좌측 사이드바의 플러그인 카테고리 클릭 시 메인 화면 영역 전체에 마운트되는 대형 풀 뷰포트 UI입니다.
2. **환경설정 탭 커스텀 폼 UI (`settings.html`, `settings.css`, `settings.js`)**:
   - 관리자 [환경설정 ⚙️] -> [플러그인 설정] 탭 카드 내부에 표시되는 전용 커스텀 입력 폼 UI입니다.
   - `settings.html`이 존재하지 않을 경우, 플러그인 클래스의 `config_schema` 파이썬 배열을 기반으로 입체적인 설정 폼이 자동 생성됩니다.

### 🎨 대시보드 테마 시스템 연동 및 UI 상속 가이드 (Dashboard Theme Integration & UI Inheritance)

BookOasis supports 8 dashboard custom themes (`purple`, `dark`, `light`, `sepia`, `blue`, `aquamarine`, `ironman`, `epaper`).
BookOasis는 8종의 대시보드 커스텀 테마를 지원합니다. 플러그인 UI가 사용자의 대시보드 테마 변경에 100% 실시간으로 연동되어 일관된 디자인을 유지하도록 아래 전역 CSS 변수를 사용하세요.

#### 🎨 Global CSS Design Tokens (전역 CSS 디자인 토큰 변수)

All plugin UI/HTML/CSS templates should use the global CSS variables below instead of hardcoded colors (e.g. `#ffffff`, `#1e293b`).
모든 플러그인 UI/HTML/CSS 작성 시 하드코딩된 색상 대신 아래 전역 변수를 사용하면 테마 변경 시 자동으로 전용 색조로 전환됩니다.

| CSS 변수 (Custom Property) | Description (설명 및 용도) | Usage Example (추천 사용 예시) |
| :--- | :--- | :--- |
| `var(--app-bg-main)` | Main background color / 메인 배경색 | 메인 컨테이너 배경 |
| `var(--app-bg-sidebar)` | Sidebar & header background / 사이드바·상단바 배경 | 헤더, 사이드바 영역 |
| `var(--app-bg-card)` | Card & container box background / 카드·박스 배경 | 위젯 카드, 테이블, 폼 박스 |
| `var(--app-bg-card-hover)` | Card hover background / 카드 호버 배경 | 마우스 오버 반응 효과 |
| `var(--app-text-primary)` | Primary text color / 기본 텍스트 색상 | 주요 제목, 본문 글씨 |
| `var(--app-text-muted)` | Muted text color / 보조 텍스트 색상 | 설명문, 타임스탬프, 캡션 |
| `var(--app-text-secondary)` | Secondary text color / 강조 보조 텍스트 | 서브 타이틀, 하이라이트 글씨 |
| `var(--app-accent)` | Theme accent color / 테마 메인 강조 색상 | 주요 버튼, 활성 탭, 뱃지 |
| `var(--app-accent-hover)` | Accent hover color / 강조 색상 호버 | 버튼 마우스 오버 시 |
| `var(--app-border)` | Primary border color / 기본 테두리 색상 | 카드/입력창 테두리 |
| `var(--app-border-light)` | Light border color / 은은한 구분선 색상 | 항목 간 구분선(`border-bottom`) |
| `var(--app-input-bg)` | Input form background / 입력창 배경색 | `input`, `select`, `textarea` |

#### 🔤 Type & Spacing Tokens (글자·여백 단계 토큰, contract 1.1.5+)

Theme-independent steps used by the core UI. Using them keeps plugin text sizes and gaps in step with the app.
테마와 무관한 코어 UI 단계입니다. 플러그인도 이 값을 쓰면 글자 크기·간격이 앱과 맞춰집니다.

| CSS 변수 | 값 | 용도 |
| :--- | :--- | :--- |
| `--app-fs-2xs` / `xs` / `sm` / `md` / `lg` / `xl` / `2xl` | 0.72 / 0.8 / 0.875 / 1 / 1.125 / 1.5 / 2rem | 배지 / 메타 / 기본 UI / 본문 / 섹션 제목 / 화면 제목 / 큰 숫자 |
| `--app-fw-regular` / `medium` / `semibold` / `bold` | 400 / 500 / 600 / 700 | 본문 / 강조 / 제목 / 큰 숫자 |
| `--app-lh-tight` / `normal` | 1.3 / 1.5 | 제목 / 본문 |
| `--app-space-1` / `1-5` / `2` / `3` / `4` / `5` / `6` / `8` / `12` | 0.25 / 0.375 / 0.5 / 0.75 / 1 / 1.25 / 1.5 / 2 / 3rem | margin · padding · gap |

#### 💻 Theme Integration Example Code (테마 연동 실전 예시 코드)

##### 1) HTML (`index.html`) & CSS (`style.css`) Sample

```html
<!-- plugins/metadata/my_plugin/index.html -->
<div class="my-plugin-card">
    <div class="my-plugin-header">
        <h4 class="my-plugin-title">플러그인 대시보드 위젯 (Plugin Dashboard Widget)</h4>
        <span class="my-plugin-badge">ACTIVE</span>
    </div>
    <p class="my-plugin-desc">현재 선택된 대시보드 테마와 100% 동기화되어 디자인이 변경됩니다.</p>
    <button class="my-plugin-btn">실행하기</button>
</div>
```

```css
/* plugins/metadata/my_plugin/style.css */
.my-plugin-card {
    background: var(--app-bg-card);
    border: 1px solid var(--app-border);
    border-radius: 8px;
    padding: 1.25rem;
    box-shadow: var(--app-shadow, 0 4px 12px rgba(0,0,0,0.1));
    transition: background-color 0.3s ease, border-color 0.3s ease;
}

.my-plugin-card:hover {
    background: var(--app-bg-card-hover);
}

.my-plugin-title {
    color: var(--app-text-primary);
    font-size: 1.1rem;
    margin: 0;
}

.my-plugin-desc {
    color: var(--app-text-muted);
    font-size: 0.88rem;
}

.my-plugin-btn {
    background: var(--app-accent);
    color: #ffffff;
    border: none;
    padding: 0.5rem 1rem;
    border-radius: 6px;
    cursor: pointer;
    font-weight: 600;
}

.my-plugin-btn:hover {
    background: var(--app-accent-hover);
}
```

##### 2) JavaScript (`script.js`) & Dynamic Theme Event Listener

```javascript
// plugins/metadata/my_plugin/script.js

// Get active dashboard theme identifier / 현재 적용된 대시보드 테마 식별자 가져오기
function getCurrentTheme() {
    return document.documentElement.getAttribute('data-app-theme') || 'purple';
}

// Observe dynamic theme attribute changes / 테마 변경 동적 감지 (HTML data-app-theme 모니터링)
const themeObserver = new MutationObserver((mutations) => {
    mutations.forEach((mutation) => {
        if (mutation.type === 'attributes' && mutation.attributeName === 'data-app-theme') {
            const newTheme = getCurrentTheme();
            console.log(`[MyPlugin] Theme changed: ${newTheme}`);
            onThemeChanged(newTheme);
        }
    });
});

themeObserver.observe(document.documentElement, { attributes: true });

function onThemeChanged(themeName) {
    // Re-render chart or canvas elements if needed / 필요 시 차트나 캔버스 재그리기
}
```

##### 3) External iframe Plugin Theme Synchronization (iframe 독립 플러그인 테마 수신)

```javascript
// Inside iframe plugin JS code / iframe 내부 플러그인 수신 코드
window.addEventListener('message', (event) => {
    if (event.data && event.data.type === 'BOOKOASIS_THEME_CHANGE') {
        const currentTheme = event.data.theme; // e.g. 'ironman', 'aquamarine'
        document.documentElement.setAttribute('data-app-theme', currentTheme);
    }
});
```

---

## 3. 플러그인 클래스 기본 계약

모든 플러그인 클래스는 `BaseMetadataProvider`를 상속해야 합니다. import 경로는 `from plugins.metadata.base import BaseMetadataProvider` 그대로이고, 실제 코드는 [plugin_framework/metadata_base.py](../plugin_framework/metadata_base.py)에 있습니다(Docker 바인드 마운트의 `plugins/` 폴더와 무관하게 이미지와 함께 갱신).

필수/권장 필드:

- `id` (str): 고유 식별자 — 네임스페이스 접두사 규칙은 §1 "플러그인 ID 네이밍 규칙" 참고
- `name` (str): UI 표시명
- `is_searchable` (bool): 수동 메타데이터 검색 모달 노출 여부
- `config_schema` (list): 설정 폼 스키마 (기본 자동 생성 폼용)
- `dashboard_widget` (dict 또는 None): 대시보드 위젯 메타 (**[플러그인] 공통 데스크 탭** 카드 또는 단독 탭 뷰 구성 정보 — 실제 홈 화면이 아님, §5 참고)
- `home_widget` (dict 또는 None): 사용자가 "내 설정 > 홈 화면 플러그인 배치 모드"를 켰을 때만 **실제 홈 대시보드**에 노출되는 위젯 매니페스트 (§5-1 참고). `dashboard_widget`과 이름이 비슷해 혼동하기 쉬우니 주의 — 둘은 별개 계약이며 원하면 동시에 선언해도 된다.
- `category_tab` (dict 또는 None): 카테고리 레벨 플러그인 매니페스트 (사이드바 카테고리 1등 시민 메뉴 등록 정보: `title`, `icon`, `order`, `sessions`)
- `detail_sidebar_widget` (dict 또는 None): 도서 상세 페이지 사이드바 위젯 매니페스트 (`title`, `order`, `sessions`)
- `smart_recommend_widget` (dict 또는 None): "스마트 추천" 화면(최근 읽은 시리즈 기준 추천, §"스마트 추천 화면 확장" 참고) 전용 위젯 매니페스트 (`title`, `order`, `sessions`) - `detail_sidebar_widget`과 완전히 같은 사고방식이지만 화면이 다르다
- `detail_view` (dict 또는 None): 도서 상세 페이지 본문 전체를 대체하는 커스텀 화면 매니페스트 (`title`, `sessions`) - §"도서 상세 페이지 본문 전체 대체" 참고
- `update_manifest` (dict 또는 None): 플러그인 내부 업데이트 선언 계약
- `admin_only` (bool, 기본 `False`): `True`로 선언하면 세션 role이 `admin`이 아닌 모든 사용자에게 이 플러그인의 모든 화면/데이터(대시보드 위젯, 홈 위젯, 카테고리 탭, 사이드바/스마트추천 위젯, 도서·주석 컨텍스트 메뉴 등 모든 contract)가 완전히 숨겨집니다. 셸 명령 실행처럼 위험한 동작을 하는 플러그인에 사용하세요. 설정 → 권한 관리의 `PERM_CATEGORY_` 매트릭스로 개별 허용할 수 없는 fail-closed 규칙이며, 그 매트릭스보다 우선 적용됩니다 — 새 계정이 생겨도 자동으로 차단 상태를 유지합니다.

### 카테고리 레벨 플러그인 (Category-Level Plugins) 규격
플러그인이 대시보드 위젯 수준을 넘어 **좌측 사이드바의 1등 시민(First-class Citizen) 카테고리 메뉴**로 등록되어 풀페이지 커스텀 UI를 제공하려면 `category_tab`을 선언합니다.

```python
class MyCategoryPlugin(BaseMetadataProvider):
    id = "my_category_plugin"
    name = "나만의 커스텀 서재"
    is_searchable = False

    category_tab = {
        "title": "나만의 커스텀 서재",
        "icon": "fa-solid fa-chart-line",
        "order": 80,
        "sessions": "all"  # 선택 사항. 아래 "노출 세션 지정" 참고
    }
```

#### 노출 세션 지정 (`sessions`)
`category_tab.sessions`로 이 플러그인이 어느 세션(일반 도서/성인 서재/오디오북/영상 강좌)의 사이드바에 노출될지 선언할 수 있습니다.

- 생략 시 기본값은 `일반 도서(general)` 단일 세션입니다(하위 호환).
- `"all"`: 4개 세션(general/adult/audiobook/video) 전체에 노출.
- `["adult"]`처럼 리스트로 특정 세션만 지정 가능. 예를 들어 성인용 콘텐츠를 다루는 플러그인은 `sessions: ["adult"]`로 선언하면 일반 도서 사이드바에는 나타나지 않고 성인 서재 세션에만 노출됩니다.
- 계정별 노출 여부(권한 on/off)는 여전히 설정 → 권한 관리의 '일반 도서' 탭 매트릭스에서 관리합니다. `sessions`는 "어느 세션에 뜰지"를, 권한 매트릭스는 "어느 사용자에게 뜰지"를 결정하는 별개의 축입니다.

#### UI 템플릿 태그 규격 (HTML5 풀 지원)
카테고리 레벨 플러그인의 `index.html`, `style.css`, `script.js` 템플릿 화면에서는 **`<canvas>`, `<svg>`, `<table>`, `<form>`, `<input>`, `<button>` 등 모든 HTML5 태그와 CSS, JS가 100% 제약 없이 자유롭게 허용**됩니다.

필수 메서드:

- `search(self, db_type, query)`
- `apply(self, db_type, book_id, item_data)`

대시보드 위젯용 공통 메서드:

- `get_dashboard_data(self, db_type, limit=10)`

반환 규격:

- 성공: `{'success': True, 'items': [...]}`
- 실패: `{'success': False, 'error': '...'}`

### 도서 상세 페이지 사이드바 위젯 (Detail Sidebar Widgets)

도서 상세 페이지 우측 사이드바(예전엔 "이 작가의 다른 도서"가 코어에 하드코딩되어 있던 영역)에
위젯을 마운트하려면 `detail_sidebar_widget`을 선언합니다. 여러 플러그인이 동시에 선언하면
`order` 순서대로 여러 섹션이 나란히 쌓여 표시됩니다(카테고리 레벨 플러그인처럼 단일 슬롯을
두고 경쟁하지 않습니다).

```python
class MyDetailSidebarPlugin(BaseMetadataProvider):
    id = "my_detail_widget"
    name = "이 책과 어울리는 음악"
    is_searchable = False

    detail_sidebar_widget = {
        "title": "이 책과 어울리는 음악",
        "order": 60,
        "sessions": "all"  # category_tab과 동일 규칙 - 생략 시 general에만 노출
    }

    def get_detail_sidebar_data(self, db_type, context):
        # context: series_name, library_id, book_id, author, genre, tags
        return {
            "success": True,
            "items": [
                {"item_type": "metric", "metric": "추천 무드", "value": "잔잔한 재즈"},
            ],
        }
```

`get_detail_sidebar_data(self, db_type, context)` 반환 규격은 대시보드 위젯(`get_dashboard_data`)의
`items`와 완전히 동일한 스키마를 공유합니다 - 학습 비용 없이 그대로 재사용할 수 있습니다:

- `item_type: "metric"` + `metric`/`value`/`description`: 도서와 무관한 자유 형식 카드. "이 도서에 맞는 음악 재생하기"처럼 코어 DB의 book id를 참조하지 않는 창의적인 위젯도 이 형태로 얼마든지 가능합니다.
- `link`(외부 URL이 있는 항목): 새 탭으로 여는 단순 링크 카드. 존재 여부를 코어가 검증하지 않으므로 완전히 자유로운 URL을 반환할 수 있습니다.
- `book_id`/`series_name`(+선택적 `library_id`, `file_format`, `cover`, `title`): 코어 도서로 연결되는 카드. 클릭 시 상세 페이지로 이동하고, `file_format`이 있으면 "이어읽기" 버튼도 표시됩니다. 존재하지 않는 book_id를 반환해도 클릭 시 정상적인 열기 실패로 처리될 뿐이라 사전 검증은 필요 없습니다.
- 응답에 `title`을 실으면 섹션 제목을 manifest 기본값 대신 동적으로 덮어씁니다(예: 도서 장르에 따라 "유사한 태그 도서"로 문구를 바꾸는 등).

참조 구현: [sample_plugins/metadata/author_other_books](../sample_plugins/metadata/author_other_books/author_other_books.py) - 코어에 있던 "이 작가의 다른 도서" 기능을 그대로 이관한 예제입니다. 관리자가 필요하면 이 폴더를 `plugins/metadata/`로 복사해 활성화하면 되고, "관련도서"/"유사한 태그 도서" 등 다른 알고리즘을 원하면 이 파일을 참고해 자유롭게 대체하면 됩니다.

**성능 주의**: `get_detail_sidebar_data()`는 도서 상세 페이지를 열 때마다 호출됩니다. 전체 도서 테이블을 훑는 집계 쿼리처럼 무거운 연산을 매번 재실행하면 위젯이 눈에 띄게 늦게 뜹니다 - `author_other_books` 샘플처럼 `self.cache_get()`/`self.cache_set()`(플러그인 전용 Redis 캐시)로 결과를 TTL 동안 재사용하는 것을 강력히 권장합니다.

### 스마트 추천 화면 확장 (Smart Recommend Widgets)

"스마트 추천" 화면(사이드바 메뉴, 최근 읽은 시리즈 탭마다 코어가 장르/태그/작가 겹침 기준으로
추천을 계산해 보여주는 화면)에도 `detail_sidebar_widget`과 똑같은 방식으로 플러그인 섹션을
덧붙일 수 있습니다. `smart_recommend_widget`을 선언하고 `get_smart_recommend_data(self, db_type,
context)`를 구현하십시오 - `context`에는 `series_name`, `library_id`만 담겨 옵니다(도서 상세
사이드바보다 정보가 적음). 반환 규격과 아이템 스키마(`book_id`/`link`/`item_type: "metric"`)는
`get_detail_sidebar_data()`와 완전히 동일합니다.

```python
class MySmartRecommendPlugin(BaseMetadataProvider):
    id = "my_smart_recommend"
    name = "커스텀 추천"
    is_searchable = False

    smart_recommend_widget = {
        "title": "커스텀 추천",
        "order": 10,  # 코어 기본 섹션(장르/태그/작가)보다 낮은 값을 주면 그 위에 먼저 노출됨
        "sessions": "all",
    }

    def get_smart_recommend_data(self, db_type, context):
        series_name = context.get("series_name")
        library_id = context.get("library_id")
        return {"success": True, "items": [...]}
```

여러 플러그인이 동시에 `smart_recommend_widget`을 선언하면 `order` 순서대로 나란히 쌓이고,
코어 기본 섹션(장르/태그/작가)은 플러그인 섹션들 뒤에 항상 고정 노출됩니다.

참조 구현: [sample_plugins/metadata/series_official_relations](../sample_plugins/metadata/series_official_relations/) -
커뮤니티가 공유하는 시리즈 관계 DB(시퀄/프리퀄/스핀오프 등)를 매칭해 `detail_sidebar_widget`과
`smart_recommend_widget`을 동시에 채우는 예제입니다. 플러그인 전용 테이블을
`self.get_db_gateway(db_type).execute("CREATE TABLE IF NOT EXISTS ...")`로 스스로 만들어
쓰는 패턴(코어 스키마 파일을 전혀 건드리지 않음)과, 설정 화면의 "지금 동기화" 버튼이
도서 컨텍스트 메뉴용 범용 RPC 엔드포인트(`run_context_menu_action`)를 재사용해 별도의
코어 라우트 없이 백그라운드 동기화를 트리거하는 패턴을 함께 참고할 만합니다.

### 도서 상세 페이지 본문 전체 대체 (Detail View)

`detail_sidebar_widget`이 사이드바의 "한 섹션"만 차지하는 것과 달리, `detail_view`는 도서 상세
페이지의 **본문(표지/제목/시놉시스/볼륨 목록 전체)** 을 플러그인의 커스텀 HTML/CSS/JS로 완전히
대체합니다. `category_tab`처럼 "단일 슬롯 교체" 계약이라, 세션(일반 도서/성인 서재/오디오북/영상
강좌)마다 관리자가 **설정 > 플러그인 관리 > 도서 상세페이지 렌더러**에서 활성화할 플러그인을
하나만 선택합니다. 기본값은 항상 코어 내장 화면이며, 사이드바 위젯(`detail_sidebar_widget`)은
어느 쪽을 선택하든 그대로 유지됩니다(별도 슬롯이라 영향받지 않음).

```python
class MyDetailViewPlugin(BaseMetadataProvider):
    id = "my_detail_view"
    name = "AniList 스타일 상세"
    is_searchable = False

    detail_view = {
        "title": "AniList 스타일 상세",
        "sessions": "all"  # category_tab과 동일 규칙 - 생략 시 general에만 노출
    }
```

플러그인 디렉토리에 `detail/index.html`, `detail/style.css`, `detail/script.js`를 두면
`category_tab`의 `index.html`/`style.css`/`script.js`와 동일한 방식(HTML5 전체 태그/CSS/JS
100% 허용)으로 서빙됩니다. `detail/script.js`는 다음 시그니처로 실행됩니다:

```javascript
// detail/script.js
// pluginId: 이 플러그인의 id
// container: 상세페이지 본문 영역 DOM 엘리먼트(#detail-page-main-content) - detail/index.html이
//            이미 주입된 상태로 전달됨
// context: { meta, books, seriesName, libraryId } - meta/books는 기존 /api/media/detail 응답과
//          동일한 구조(도서 목록, 표지, 시놉시스 등)
function render(pluginId, container, context) {
    const { meta, books } = context;
    container.querySelector('.my-title').textContent = meta.series_name;
    // books.forEach(...)로 볼륨 목록을 원하는 레이아웃으로 직접 렌더링
}
render(pluginId, container, context);
```

번들 로드는 `GET /api/media/plugins/<plugin_id>/detail-ui`로 이루어지며, `detail_view`를
선언하지 않은 플러그인이나 비활성화된 플러그인에는 404를 반환합니다.

### 음성으로 듣기 열기 (`window.openListen`)

`detail_view`처럼 볼륨 목록을 직접 그리는 플러그인도 코어와 같은 "듣기" 버튼을 붙일 수 있습니다.
`window.openReader`와 같은 방식의 전역 함수입니다(서버 API를 따로 부를 필요 없음).

```javascript
// TXT/EPUB만 들을 수 있다 (음성 합성은 브라우저에서 텍스트로 한다)
if (window.canListen && window.canListen(book.file_format)) {
    btn.addEventListener('click', function (e) {
        e.stopPropagation();                 // 카드 클릭(뷰어 열기)과 겹치지 않게
        window.openListen(book.id);          // 두 번째 인자 dbType 생략 시 현재 세션
    });
}
```

- 새 탭으로 열고, 준비되면 바로 재생을 시도합니다(브라우저가 자동재생을 막으면 화면에 "탭해서 듣기"가 뜸).
- 읽기↔듣기 위치 동기화, 진행도 반영, 닫을 때 원래 창 갱신은 코어가 처리합니다.
- iframe/외부 링크처럼 전역 함수를 쓸 수 없는 곳에서는 URL로 열어도 됩니다:
  `/listen?book_id=<id>&db_type=<general|adult>&autoplay=1` (컨텍스트 메뉴 액션의 `open_url`에도 사용 가능).

### 플러그인 내부 업데이트 계약 (`update_manifest`)

업데이트 버튼 노출/실행 규칙은 코어 하드코딩이 아니라, **각 플러그인 클래스 내부의 `update_manifest` 선언**으로 동작합니다.

예시 (`stats_dashboard` 방식):

```python
update_manifest = {
    "enabled": True,
    "provider": "github-raw",
    "raw_base_url": "https://raw.githubusercontent.com/<org>/<repo>/<branch>/plugins/metadata/<plugin_id>",
    "files": ["<plugin_module>.py", "__init__.py", "VERSION"],
    "version_file": "VERSION",
    "version_key": "plugin version",
    "show_sample_update_button": True,
}
```

필드 설명:

- `enabled`: 업데이트 기능 사용 여부
- `provider`: 현재 `github-raw`만 지원
- `raw_base_url`: 플러그인 파일 원본 경로
- `files`: 업데이트 시 교체할 파일 목록
- `version_file`: 버전 파싱 대상 파일
- `version_key`: 버전 JSON 키 (권장: `plugin version`)
- `show_sample_update_button`: 환경설정 화면에 샘플 업데이트 버튼 노출 여부

실행 정책:

- 업데이트는 `현재 버전 < GitHub 버전`일 때만 허용
- `raw_base_url/files`가 GitHub에 아직 없으면 404가 정상이며, 푸시 이후 재시도

---

## 4. 설정 UI 및 config_schema

플러그인 설정값은 `settings` 테이블의 `PLUGIN_CONFIG_{id}`에 JSON 문자열로 저장됩니다.

지원 필드 타입:

- `text`, `password`, `number`
- `checkbox`
- `select` (`options` 필요)

예시:

```python
config_schema = [
    {"key": "API_KEY", "label": "API Key", "type": "password", "required": True},
    {"key": "ENABLE_PROXY", "label": "프록시 사용", "type": "checkbox", "default": False},
    {"key": "REGION", "label": "지역", "type": "select", "options": [
        {"value": "kr", "label": "한국"},
        {"value": "us", "label": "미국"}
    ]}
]
```

### 커스텀 설정 UI (선택)

폴더 기반 플러그인에 아래 파일을 추가하면 설정 탭에서 자동 반영됩니다.

- `index.html`: 플러그인 전용 설정 마크업
- `style.css`: 플러그인 전용 스타일
- `script.js`: 플러그인 전용 초기화 로직

---

## 5. 대시보드 위젯 및 플러그인 데스크 계약

독립된 **[플러그인]** 카테고리 화면에 카드를 노출하거나 단독 탭으로 렌더링되기를 원하면 `dashboard_widget`를 정의하고 `get_dashboard_data()`를 구현하십시오.

예시:

```python
dashboard_widget = {
    'title': '신간 위젯',
    'subtitle': '외부 API 신간 목록',
    'provider': 'Example',
    'icon': 'fa-solid fa-book-open',
    'limit': 10,
    'all_desk_tab': True,  # (선택) True 시 공통 데스크 카드가 아닌 단독 전체화면 탭으로 동적 렌더링됨 (기본값: False)
    'supported_types': ['general'],  # (선택) 노출을 허용할 보관함 DB 타입 지정 (생략 시 일반/성인 둘 다 노출)
}

def get_dashboard_data(self, db_type, limit=10):
    # 내부 fetch 헬퍼 호출
    return {'success': True, 'items': []}
```

### 배치 및 정렬 (Sortable.js)
- `'all_desk_tab': False` (혹은 지정 안 함) 상태의 플러그인들은 **[공통 데스크]** 탭 내의 반응형 카드 그리드 리스트에 함께 렌더링됩니다.
- 이 영역의 위젯 카드들은 **마우스 드래그 앤 드롭**을 통해 자유롭게 순서를 바꿀 수 있으며, 브라우저 `localStorage`에 정렬 상태가 보관되어 새로고침 후에도 순서가 유지됩니다.

권장 사항:

- 외부 공개 메서드는 `get_dashboard_data()`만 유지
- 플러그인 내부 구현은 private helper(`_fetch_items`)로 분리

---

## 5-1. 홈 대시보드 위젯 계약 (`home_widget`)

`dashboard_widget`은 **[플러그인] 공통 데스크 탭**(별도 사이드바 메뉴)에만 카드를 꽂는다. 사용자가
접속했을 때 가장 먼저 보는 **실제 홈 화면**(독서 인사이트/최근 읽은 도서/신규 추가 도서가 있는
그 화면)에 위젯을 노출하려면 별도로 `home_widget`을 선언해야 한다.

단, `home_widget`은 **사용자가 "내 설정 > 홈 화면 플러그인 배치 모드"를 켰을 때만** 노출된다.
이 모드가 꺼져 있는(기본값) 사용자에게는 코어가 기존 고정 레이아웃을 그대로 보여주고,
`home_widget`을 선언한 플러그인이 있어도 아무 영향이 없다 — 즉 플러그인을 설치했다고 해서
플러그인을 쓰지 않는 사용자의 홈 화면이 강제로 바뀌지 않는다.

플러그인 배치 모드를 켠 사용자에게도 `home_widget`이 자동으로 나타나지는 않는다. 설치된
플러그인이 많아질수록 원치 않는 위젯까지 전부 뜨는 걸 막기 위해, 홈 화면 하단의 "+ 위젯
추가" 목록에서 사용자가 직접 골라야 레이아웃에 들어간다(제거도 카드의 × 버튼으로 마찬가지
방식). 즉 플러그인 개발자 입장에서는 "설치 = 즉시 노출"이 아니라 "설치 = 카탈로그에 등장"이라는
점을 기억해 둘 것.

```python
home_widget = {
    'title': '오늘의 추천곡',
    'subtitle': 'Karaoke Plugin',
    'icon': 'fa-solid fa-music',
    'order': 60,       # 코어 3섹션은 각각 10/20/30을 쓴다 - 그보다 큰 값을 주면 기본적으로 뒤에 배치됨
    'limit': 10,
    'sessions': 'all',  # _resolve_plugin_sessions()와 동일 규칙 (all / 리스트 / 미지정→general)
    'layout': 'grid',  # 'full'(기본) | 'grid' - 아래 설명 참고
    'size': 2,  # 'grid'일 때만 의미 있음. 1(기본)/2/3 - 아래 설명 참고
}

def get_dashboard_data(self, db_type, limit=10):
    # dashboard_widget과 동일한 메서드를 그대로 재사용한다 - 신규 메서드 불필요
    return {'success': True, 'items': []}
```

### 커스텀 CSS/이미지 (`dashboard.html` / `dashboard.css` / `dashboard.js`)

`get_dashboard_data()`가 반환하는 `items`는 기본적으로 프론트의 안전한 화이트리스트
렌더러(`sanitizePluginHtml()`)로만 표시되어 텍스트/소수 인라인 태그 외에는 꾸밀 수 없다.
완전한 CSS나 이미지가 필요하면 플러그인 디렉토리에 `dashboard.html`(선택: `dashboard.css`,
`dashboard.js`)을 두면 된다 — category_tab의 `index.html`/`style.css`/`script.js`와 동일한
서빙 방식이다.

```
sample_plugins/metadata/<plugin_id>/
  dashboard.html   # 위젯 내부 마크업
  dashboard.css    # 위젯 전용 스타일 (완전한 CSS, 이미지 배경 등 자유롭게 사용 가능)
  dashboard.js     # (선택) function(pluginId, shadowRoot, items) { ... } 형태로 실행됨
```

프론트는 위젯마다 **Shadow DOM**을 만들어 그 안에서만 이 마크업/CSS를 렌더링한다. 즉:

- 이 위젯의 CSS가 다른 위젯이나 앱 전역 스타일(`style.css` 등)로 새어나가지 않는다.
- 반대로 앱 전역 CSS도 이 위젯 내부로 스며들지 않는다 — 완전히 새로 스타일링해야 한다.
- `dashboard.js`가 있으면 `new Function('pluginId', 'shadowRoot', 'items', dashboard.js내용)`
  형태로 실행되어 shadow root 내부 DOM만 조작할 수 있다(카테고리 탭의 `script.js`가
  `container`를 받는 것과 동일한 패턴, 다만 격리를 위해 컨테이너 대신 shadow root를 받음).

**주의:** `dashboard.html`/`dashboard.js` 코드 자체는 category_tab 뷰와 동일하게 완전히
신뢰된다(관리자가 설치한 플러그인이므로). 하지만 `get_dashboard_data()`가 반환한 동적 값(외부
API 응답, 파일명 등)을 이 마크업 안에 문자열로 끼워 넣을 때 이스케이프하는 책임은 플러그인에
있다 — Shadow DOM은 스타일/DOM 격리를 해줄 뿐, 플러그인이 직접 만든 XSS 취약점까지 막아주지는
않는다.

이 파일들이 없으면 기존처럼 `items` + 화이트리스트 렌더러 경로가 그대로 동작한다(하위 호환,
기존 플러그인은 아무것도 바꾸지 않아도 됨).

### 배치 형태 (`layout`)

홈 화면은 CSS Grid 컨테이너라, 위젯마다 `layout`을 선언해 1열을 통째로 차지할지 여러 위젯이
카드 형태로 한 행에 나란히 배치될지 고를 수 있다.

- `'full'` (기본값, 미지정 시): 코어 3섹션(독서 인사이트/최근 읽은 도서/신규 추가 도서)과 같은
  방식 — 화면 전체 폭을 차지하는 1개 행.
- `'grid'`: 다른 `layout: 'grid'` 위젯들과 함께 `minmax(320px, 1fr)` 그리드 셀에 카드 형태로
  배치되어, 화면 폭이 충분하면 여러 개가 한 행에 나란히 보인다. `size`로 몇 칸을 이어 붙일지
  고를 수 있다: `1`(기본, 셀 1개) / `2`(2개) / `3`(3개). 화면이 좁아 그만큼 컬럼이 없으면
  그리드가 알아서 다음 줄로 넘긴다.

### 테두리 (`frame`, BookOasis 2.9.4+)

기본(`'card'`, 미지정 시)은 코어가 위젯 위에 제목줄(아이콘·제목·제공·제거 ×)을 붙인 카드로 감싼다.
`'none'`이면 제목줄·카드 여백·테두리 없이 `dashboard.html` 내용이 곧 위젯이 된다 — 배너처럼 그림
자체가 화면인 위젯용이다. 제거(×) 버튼은 마우스를 올렸을 때 위젯 오른쪽 위에 겹쳐 나온다.
예시: `sample_plugins/metadata/home_banner/`.

플러그인 배치 모드가 켜진 사용자는 홈 화면에서 코어 위젯(독서 인사이트/최근 읽은 도서/신규
추가 도서)과 `home_widget` 플러그인 카드를 함께 드래그로 재배치할 수 있으며, 순서는 기기 간
동기화를 위해 서버(사용자 개인화 설정)에 저장된다. 자세한 배경/설계는
[docs/plan_home_dashboard_pluginization.md](./plan_home_dashboard_pluginization.md)를 참고하십시오.

### 권장: `get_dashboard_data()`는 빠르게, 느리면 반드시 캐싱

홈 화면 레이아웃(카드 배치 순서/폭)은 서버가 페이지 렌더링 시점에 이미 확정해서 내려주므로
더 이상 화면이 재배치되며 흔들리는 일은 없다. 하지만 각 카드의 **내용물**은 카드 껍데기가
보인 뒤 `get_dashboard_data()` 결과가 도착해야 채워지는 구조라, 이 메서드가 느린 플러그인은
그 카드만 로딩 스피너가 오래 남아있게 된다(다른 위젯이나 코어 섹션에는 영향 없음 - 위젯별로
독립적으로 병렬 fetch된다).

- 외부 API를 호출하는 플러그인은 반드시 `self.cache_get()`/`self.cache_set()`(Redis, TTL 지정
  가능)로 결과를 캐싱해서, 매 홈 화면 로드마다 외부 API를 다시 때리지 않게 하십시오.
- DB 조회가 무거우면(전체 테이블 스캔 등) 캐싱뿐 아니라 쿼리 자체를 가볍게 하거나 인덱스를
  확인하십시오 (`sample_plugins/metadata/stats_dashboard`가 참고할 만한 예시).
- 절대 `get_dashboard_data()` 안에서 초 단위로 걸리는 동기 네트워크 호출을 캐싱 없이 매번
  수행하지 마십시오 - 사용자가 홈 화면을 열 때마다(세션 전환 포함) 호출되는 경로입니다.

---

## 6. 도서 컨텍스트 메뉴 확장 계약

도서 카드(대시보드/목록/상세 공통)의 컨텍스트 메뉴에 플러그인 항목을 동적으로 노출할 수 있습니다.

플러그인 선택 구현 메서드:

- `get_context_menu_items(self, db_type, context)`
- `run_context_menu_action(self, db_type, action_id, context)`

`get_context_menu_items()` 반환 예시:

```python
def get_context_menu_items(self, db_type, context):
    return [
        {
            'id': 'open_vendor_search',
            'label': '벤더 사이트에서 제목 검색',
            'icon': 'fa-solid fa-up-right-from-square',
        }
    ]
```

`run_context_menu_action()` 반환 규격:

- 성공: `{'success': True, 'message': '...', 'open_url': 'https://...'}`
- 실패: `{'success': False, 'error': '...'}`

프런트 렌더링 메모:

- 컨텍스트 메뉴는 `plugin_name` 기준으로 자동 그룹화되어 섹션/구분선 UI로 출력됩니다.
- 같은 플러그인이 여러 항목을 반환하면 한 그룹 아래로 묶여 표시됩니다.

#### 앱 내부의 카테고리 플러그인 화면으로 바로 이동 (`open_category`)

`open_url`은 항상 새 탭/팝업으로 여는 외부 링크용입니다. 대신 이 플러그인 자신의
`category_tab` 풀페이지 UI로 **같은 탭에서 바로 이동**시키고 싶다면(예: "이 책으로
독후감 쓰기" 클릭 → 사이드바 이동 없이 곧장 작성 화면으로), 반환값에 `open_url`
대신 `open_category`를 실어 보내면 됩니다.

```python
return {
    'success': True,
    'message': '독후감 아카이브로 이동합니다.',
    'open_category': f'plugin_{self.id}',  # 'plugin_<plugin_id>' 고정 규격
}
```

- `open_category`가 있으면 `open_url`보다 우선 처리되며, 새 팝업을 열지 않고
  `selectCategory('plugin_<plugin_id>')`로 화면만 전환합니다.
- 이 값은 "어느 화면으로 갈지"만 알려줄 뿐 "어떤 책 때문에 왔는지"는 넘겨주지
  않습니다. 특정 책 컨텍스트를 이어서 보여주고 싶다면(작성 폼 자동 채우기 등),
  플러그인이 자신의 저장소에 "마지막으로 선택된 책" 같은 상태를 별도로 기록해두고
  풀페이지 UI가 로드될 때 그 상태를 조회해 반영하십시오. 실전 예시는
  `sample_plugins/metadata/reading_review/reading_review.py`의 `_action_open_reading_review()`/
  `get_focus` 액션과 `script.js`의 `checkFocus()`를 참고하십시오.

`context` 기본 필드:

- `book_id`
- `book_title`
- `is_volume_detail`
- `library_id`

코어 관점:

- 코어는 공통 엔드포인트/공통 스키마만 처리
- 실제 메뉴 항목 정의/동작은 플러그인 내부에서만 구현

`stats_dashboard` 컨텍스트 메뉴 예시:

- 항목: `독서 통계 요약 보기`
- 액션: 현재 라이브러리 통계를 조회하여 토스트 메시지로 반환

### 샘플: 네이버 도서 검색 컨텍스트 메뉴

네이버 도서 검색처럼 "현재 책 제목으로 외부 검색 페이지를 여는" 플러그인은 가장 만들기 쉬운 예시입니다. API 키가 필요 없고, 컨텍스트 메뉴 계약만으로 동작합니다.

샘플 파일:

- [sample_plugins/metadata/naver_book/naver_book.py](../sample_plugins/metadata/naver_book/naver_book.py)

핵심 동작:

- `book_id`, `book_title`을 컨텍스트에서 읽습니다.
- 필요하면 `self.get_db_gateway(db_type)`로 `books` 테이블의 최신 `title`, `author`를 다시 조회합니다.
- `run_context_menu_action()`에서 `open_url`을 반환하여 네이버 도서 검색을 새 탭으로 엽니다.

예시 반환값:

```python
{
    'success': True,
    'message': '네이버 도서 검색 페이지를 새 탭으로 엽니다.',
    'open_url': 'https://book.naver.com/search/search.naver?query=...'
}
```

## 7. 하이라이트(주석) 컨텍스트 메뉴 확장 계약

EPUB/TXT 뷰어에서 텍스트를 선택해 만든 하이라이트(형광펜)를 우클릭(PC)/롱프레스(모바일)하면 뜨는
컨텍스트 메뉴에도 도서 컨텍스트 메뉴와 동일한 방식으로 플러그인 항목을 노출할 수 있습니다.
코어는 하이라이트 저장/앵커링/렌더링만 담당하고, "이 하이라이트로 무엇을 할지"(예: 옵시디언/노션으로
내보내기, 외부 메모 앱 연동 등)는 전적으로 플러그인 몫입니다.

플러그인 선택 구현 메서드:

- `get_annotation_context_menu_items(self, db_type, context)`
- `run_annotation_context_menu_action(self, db_type, action_id, context)`

반환 규격은 도서 컨텍스트 메뉴와 동일합니다 (`get_context_menu_items`/`run_context_menu_action` 참고).

`context` 필드:

- `annotation_id`
- `book_id`
- `book_title` — **서버가 항상 DB의 최신 값으로 덮어써서 전달**합니다 (클라이언트가 보낸 값은 조회
  실패 시의 폴백일 뿐이라 신뢰하지 마세요)
- `series_name` — 시리즈가 아닌 단권이면 `null`
- `cover_image` — 앱 기준 상대 경로(`/covers/...`)로 정규화된 커버 이미지 URL. 커버가 없으면 `null`
- `format` (`epub` 또는 `txt`)
- `chapter_idx` (TXT는 `null`)
- `quote` — 하이라이트한 원문 텍스트
- `note` — 사용자가 남긴 메모 (없으면 `null`)
- `color`

> `book_title`/`series_name`/`cover_image`는 코어가 `book_id`로 매번 `books` 테이블을 직접
> 재조회해서 채워 넣습니다 — 플러그인이 `self.get_db_gateway(db_type)`로 따로 재조회할 필요가
> 없습니다. 이 프로젝트의 파일명 관례상 `book_title`에는 보통 권/화 번호가 이미 포함돼 있어서
> (예: `05권`, `제1화 ...`) 별도의 "편수" 필드 없이도 `book_title` + `series_name` 조합으로
> 어떤 책의 몇 번째 권/화인지 충분히 식별할 수 있습니다.

예시:

```python
def get_annotation_context_menu_items(self, db_type, context):
    return [
        {
            'id': 'export_to_obsidian',
            'label': '옵시디언으로 내보내기',
            'icon': 'fa-solid fa-file-export',
        }
    ]

def run_annotation_context_menu_action(self, db_type, action_id, context):
    if action_id != 'export_to_obsidian':
        return {'success': False, 'error': 'unknown action'}

    quote = context.get('quote', '')
    book_title = context.get('book_title', '')
    series_name = context.get('series_name') or book_title
    cover_image = context.get('cover_image')  # 필요하면 노트 프론트매터에 첨부
    note_body = f"> {quote}\n\n출처: {series_name} — {book_title}"
    # 예: 옵시디언 Advanced URI 플러그인의 obsidian:// 스킴으로 새 노트 생성
    obsidian_url = f"obsidian://new?vault=MyVault&content={note_body}"
    return {'success': True, 'message': '옵시디언으로 전송했습니다.', 'open_url': obsidian_url}
```

### 사용자 입력이 필요한 액션 (`prompt` 응답)

"메모/주석을 직접 입력해서 남기기"처럼 실행 전에 텍스트 입력을 받아야 하는 액션도 지원합니다.
`run_annotation_context_menu_action()`은 서버에서 실행되는 헤드리스 응답이라 직접 입력창을 띄울 수
없으므로, 대신 **"이런 입력을 보여줘 달라"는 요청을 반환**하면 프런트가 모달을 띄워 값을 받은 뒤
**같은 `action_id`로 액션을 다시 호출**합니다. 이번엔 `context['prompt_value']`에 사용자가 입력한
값이 담겨 오므로, 그 값의 유무로 "최초 호출"과 "입력 받은 뒤 재호출"을 구분하면 됩니다.

`prompt` 요청 반환 규격:

```python
{
    'success': True,
    'prompt': {
        'title': '메모 추가',
        'message': '이 하이라이트에 대한 메모를 입력하세요.',  # 선택
        'placeholder': '메모 내용...',                          # 선택
        'default_value': '',                                    # 선택, 기존 값 채워주기용
        'multiline': True,                                      # 선택, 기본값 True(textarea)
        'submit_label': '저장',                                 # 선택
    }
}
```

전체 예시 — 메모를 코어 DB가 아니라 **플러그인이 직접 관리하는 저장소(JSONL 파일이든, 별도
SQLite든 자유)에 저장**하는 패턴:

```python
def get_annotation_context_menu_items(self, db_type, context):
    return [{'id': 'add_note', 'label': '메모/주석 추가', 'icon': 'fa-solid fa-pen'}]

def run_annotation_context_menu_action(self, db_type, action_id, context):
    if action_id != 'add_note':
        return {'success': False, 'error': 'unknown action'}

    if 'prompt_value' not in context:
        # 1단계: 아직 입력을 안 받았으니 입력창을 띄워 달라고 요청
        return {
            'success': True,
            'prompt': {
                'title': '메모/주석 추가',
                'placeholder': '이 구절에 대한 생각을 적어보세요',
                'default_value': self._load_note(context['annotation_id']) or '',
                'submit_label': '저장',
            }
        }

    # 2단계: 사용자가 입력한 값과 함께 재호출됨 - 여기서 실제 저장 수행
    note_text = context['prompt_value']
    self._save_note(context['annotation_id'], note_text)  # 예: JSONL append, sqlite3 UPSERT 등 자유
    return {'success': True, 'message': '메모가 저장되었습니다.', 'marker': '*'}
```

사용자가 모달에서 "취소"를 누르면 재호출 없이 그대로 종료됩니다(코어가 알아서 처리하므로 플러그인
쪽에서 취소 케이스를 따로 신경 쓸 필요 없음).

### 저장 위치를 코어가 모를 때의 시각적 표시 (`marker` 응답 필드)

메모/주석을 `note` 컬럼이 아니라 플러그인 자체 저장소(JSONL, 자체 SQLite 등)에 두면, 코어는
"이 하이라이트에 뭔가 달려 있는지" 전혀 모르기 때문에 화면에서 구분이 안 됩니다 — 저장은 되는데
다시 확인할 방법이 없는 문제가 생깁니다. 이를 위해 `run_annotation_context_menu_action()`의
반환값에 `marker` 키를 넣으면, 코어가 그 값을 `book_annotations.plugin_marker` 컬럼에 저장하고
**하이라이트 바로 뒤에 위첨자로** 그려줍니다.

- `marker`에 문자열(예: `'*'`, `'📝'`)을 넣으면 설정/갱신, 빈 문자열이나 `None`을 넣으면 표시를 지웁니다.
- 코어는 이 값의 **의미를 전혀 해석하지 않습니다** — 그냥 "표시할지 말지, 뭘로 표시할지"만 위임받은
  겁니다. 실제 메모 내용은 여전히 플러그인 저장소에만 있습니다.
- 여러 플러그인이 같은 하이라이트에 각자 `marker`를 설정하면 마지막으로 저장한 값으로 덮어써집니다
  (동시에 여러 플러그인의 표시를 함께 보여주는 기능은 아직 없습니다).
- `get_annotation_context_menu_items()`는 메뉴가 열릴 때마다 새로 호출되므로, 그 안에서 자체
  저장소를 조회해 메뉴 라벨을 상태에 따라 바꿔주면(예: "메모 작성" ↔ "메모 보기·수정") 더 자연스럽습니다.

### 샘플: 하이라이트 메모 (prompt 왕복 + JSONL 저장)

위 계약을 그대로 구현한 실행 가능한 샘플 플러그인입니다. `get_annotation_context_menu_items`/
`run_annotation_context_menu_action`, 2단계 `prompt` 왕복, 코어 DB를 쓰지 않고 플러그인 자신의
JSONL 파일에 메모를 append하는 저장 패턴을 한 파일 안에서 전부 보여줍니다.

샘플 파일:

- [sample_plugins/metadata/highlight_notes_sample/highlight_notes_sample.py](../sample_plugins/metadata/highlight_notes_sample/highlight_notes_sample.py)

참고:

- 하이라이트 저장/조회/삭제 REST API(`/api/v1/books/<book_id>/annotations`,
  `/api/v1/annotations/<annotation_id>`)는 세션 인증만 있으면 플러그인 웹뷰(`category_tab` UI)의
  `fetch()`로도 직접 호출 가능합니다. 컨텍스트 메뉴 없이 "책 전체 하이라이트 일괄 내보내기" 같은
  기능을 만들 때는 이 API를 그대로 쓰면 됩니다.
- Notion/Obsidian 같은 외부 서비스로의 실제 전송(API 키, OAuth 등)은 코어가 대행하지 않습니다 —
  `open_url`로 그 서비스의 URI 스킴/웹훅을 여는 방식이 가장 간단합니다.

### 웹훅 연동 (최신 권장 방식)

최신 권장 방식은 `.env`가 아니라 **플러그인 설정 화면**에서 웹훅 대상을 구성하는 것입니다.

추가로 스캐너는 신규 도서를 감지하면 자동으로 `scan.new_books_detected` 이벤트를 발송합니다.

- payload: `db_type`, `library_id`, `library_name`, `new_books_count`, `sample_titles`
- `db_type`은 `general`/`adult`뿐 아니라 `audiobook`도 포함됩니다. 오디오북 스캐너(`services/audiobook_scanner.py`)는 별도 파이프라인이지만 동일한 `on_scan_new_books_detected` 훅 경로를 재사용하도록 연결되어 있어, 별도 처리 없이 같은 플러그인 훅으로 오디오북 신간도 감지됩니다. 자세한 내부 동작은 [spec_scanner_logic.md](./spec_scanner_logic.md#3-오디오북-스캐너-완전히-분리된-파이프라인)를 참고하세요.

### 비공개(private) 플러그인 선택적 활성화 (ADD_PLUGIN, 베타 테스트 단계)

커뮤니티 개발자와 합의된 규약입니다. `plugins/metadata/` 디렉토리에 코드가 존재하면 누구나 그 플러그인을 볼 수 있기 때문에, 특정 운영자에게만 배포되는 비공개 플러그인(예: 사내/유료 플러그인)은 **운영자가 명시적으로 opt-in하지 않는 한 자기 자신을 비활성 상태로 유지**해야 합니다.

> ⚠️ 베타 테스트 단계이므로 현재는 고정된 단일 plugin_id **`security-bookoasis-plugin`** 하나만 지원합니다. 다른 plugin_id를 등록해도 무시되며, 다중 plugin_id 허용목록 방식은 아직 지원하지 않습니다(추후 필요 시 확장 예정).

- 운영자는 `.env` 또는 `docker-compose.override.yml`의 `environment:` 항목에 `ADD_PLUGIN=security-bookoasis-plugin`을 정확히 설정합니다.
- (선택) 환경설정 화면 없이도 DB `settings` 테이블에 `ADD_PLUGIN` 키를 직접 저장하면 이 값이 `.env` 값보다 우선 적용됩니다.
- 플러그인 코드는 자신의 활성화 여부를 결정하는 시점(예: `on_scan_new_books_detected`, `get_dashboard_data`, `search` 등 훅 진입부)에 아래 API를 호출해 `ADD_PLUGIN` 값이 자신의 고정 plugin_id와 정확히 일치하는지 확인합니다. 일치하지 않으면 아무 동작도 하지 않고 조용히 빈 결과/`success: False`를 반환해야 합니다.

```
GET /api/media/plugins/add-plugin-check?plugin_id=security-bookoasis-plugin
```

응답 예시:

```json
{"success": true, "plugin_id": "security-bookoasis-plugin", "enabled": true}
```

- 이 API는 로그인 세션 없이 호출할 수 있습니다. 단, 3.3.3 이하 서버는 401을 반환해 `ADD_PLUGIN`을 맞게 설정해도 "비활성화"로 처리됩니다. 3.3.4 이상에서 쓰십시오(플러그인 코드는 고칠 필요가 없습니다).
- 조회한 `plugin_id`가 고정값과 일치하는지 여부만 반환하며, 서버에 설정된 `ADD_PLUGIN` 값 자체는 절대 노출하지 않습니다.
- 이 게이트는 기존 `PLUGIN_ENABLED_{id}` DB 토글(관리자 UI에서 켜고 끄는 값)과는 별개입니다. `ADD_PLUGIN`은 "존재 자체를 드러낼지"를 결정하고, `PLUGIN_ENABLED_{id}`는 이미 노출이 허용된 플러그인의 통상적인 on/off를 담당합니다.

**샘플 코드**: [plugins/metadata/__template_add_plugin_gate.py](../plugins/metadata/__template_add_plugin_gate.py)를 그대로 복사해 시작하세요. 파일명이 `__`로 시작하므로 플러그인 자동 탐색 대상에서 제외되어(다른 템플릿인 `__template_dashboard_plugin.py`와 동일한 관례) 그대로 두어도 실제 플러그인으로 로드되지 않습니다. `_is_add_plugin_enabled()`가 위 API를 호출해 결과를 60초간 캐시하고, 네트워크 오류 시에도 항상 "비활성화"로 안전하게 처리(fail-closed)하는 예시이며, `search`/`apply`뿐 아니라 `on_scan_new_books_detected` 같은 훅에도 동일한 패턴을 적용하는 법을 보여줍니다.

### 신규도서 웹훅 알림 예제 플러그인

- 경로: `sample_plugins/metadata/webhook_new_books_notify/webhook_new_books_notify.py`
- 동작: 스캔 완료 후 신규 도서가 있으면 `on_scan_new_books_detected` 훅에서 설정된 다중 웹훅 대상으로 전송
- 지원 포맷: `discord`, `slack`, `telegram`, `generic`, `custom`
- 참고: `.env` 없이 플러그인 설정만으로 동작합니다.

사용 방법:

1. 환경설정 > 플러그인 설정에서 `신규도서 웹훅 알림` 활성화
2. `ENABLE_SCAN_WEBHOOK_NOTIFY=true` 저장
3. `WEBHOOK_TARGETS_JSON` 입력
4. (선택) `CUSTOM_EVENT_PAYLOAD_JSON`, `MAX_SAMPLE_TITLES`, `REQUEST_TIMEOUT_SEC` 조정
5. 라이브러리 스캔 실행

테스트 URL 빠른 검증:

1. `https://webhook.site` 접속 후 임시 수신 URL 발급
2. 아래처럼 `WEBHOOK_TARGETS_JSON`에 테스트 타깃 추가
3. 스캔 실행 후 webhook.site 수신 로그에서 요청 본문(JSON) 확인

```json
[
    {
        "name": "webhook-site-test",
        "url": "https://webhook.site/your-uuid",
        "format": "generic",
        "method": "POST"
    }
]
```

응답 판별 테스트(httpbin):

```json
[
    {
        "name": "httpbin-ok",
        "url": "https://httpbin.org/post",
        "format": "custom",
        "method": "POST",
        "body": {
            "ok": true,
            "event": "{{event}}",
            "count": "{{new_books_count}}"
        },
        "success_path": "json.ok"
    }
]
```

주의: 테스트 URL에는 토큰/개인정보가 포함된 실제 운영 payload를 보내지 마십시오.

### 표준 이벤트 웹훅 스키마 (book.new / book.read / book.finish)

커뮤니티 연동용 표준 이벤트 웹훅은 아래 형태를 권장합니다.

- Endpoint: `POST http://<server>/webhook`
- Event: `book.new`, `book.read`, `book.finish`
- 공통 최상위 키: `event`, `user`, `Account`, `Metadata`

예시:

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

포맷 제약(중요):

- EPUB/TXT는 물리 페이지가 고정되지 않으므로 `totalPages`는 `null`일 수 있습니다.
- 이 경우 진행률은 `progress`(0~100 퍼센트)를 기준으로 처리하십시오.
- `currentLocation`은 포맷별 포인터로 해석하십시오.
    - EPUB: `href`/`cfi`/`spine` 기반 문자열
    - TXT: `chunk:N` 형태
    - 고정 페이지 포맷(PDF/ZIP/CBZ): `page:N` 형태

권장 소비 정책:

- 완독 판정은 `progress` 또는 `book.finish` 이벤트를 우선 사용
- `totalPages`는 보조 정보로만 사용

#### `tts.ready` — 듣기 서버 미리 만들기 완료

관리자가 "듣기 서버 미리 만들기"를 켠 서버에서, 사용자가 요청한 책의 음성이 다 만들어지면 한 번 발행됩니다.
`Account`는 요청한 사용자이고, `Metadata`는 책 정보와 만들 때 쓴 듣기 설정입니다(진행률 관련 키는 없음).

```json
{
    "event": "tts.ready",
    "user": true,
    "Account": { "id": 7, "title": "사용자이름" },
    "Metadata": {
        "type": "book",
        "format": "epub",
        "title": "책 제목",
        "author": "저자 이름",
        "bookId": 1234,
        "session": "general",
        "voice": "F1",
        "steps": 4,
        "speed": 1.05,
        "pieces": 2130
    }
}
```

- `session`은 `general` 또는 `adult`입니다. 성인 도서 알림을 외부로 보낼지는 수신 쪽에서 판단하십시오.
- 같은 내용이 사람용 알림 채널(`WEBHOOK_DISCORD_URL`, `WEBHOOK_TELEGRAM_*`, `WEBHOOK_NOTIFY_URLS`)에도 `[BookOasis] tts.ready`로 전송됩니다.

### 표준 이벤트 전송 환경변수

코어 표준 이벤트 웹훅은 아래 환경변수로 제어합니다.

- `WEBHOOK_EVENT_ENDPOINT` 또는 `WEBHOOK_EVENT_ENDPOINTS`
- `WEBHOOK_EVENT_TIMEOUT`
- `WEBHOOK_EVENT_RETRY`
- `WEBHOOK_EVENT_SECRET` (HMAC 서명, 헤더: `X-BookOasis-Signature`)

참고:

- 기존 `WEBHOOK_TARGETS_JSON` 기반 플러그인 방식과 병행 가능합니다.
- 표준 이벤트는 플러그인 제작자가 공통 계약만으로 수신 로직을 구현할 수 있도록 설계되었습니다.

---

## 7. 플러그인 개발자 릴리즈 절차 (자동 업데이트 포함)

1. 플러그인 코드 변경 후 `VERSION`의 `plugin version`을 증가
2. 플러그인 클래스의 `update_manifest` 경로/파일 목록이 실제 리포지토리와 일치하는지 점검
3. GitHub에 push 후 `raw_base_url`에서 파일 직접 열람(404 해소 확인)
4. 환경설정 > 플러그인 설정에서 샘플 업데이트 버튼 실행
5. `현재 < GitHub` 조건에서만 업데이트되는지, 동일/낮은 GitHub 버전에선 차단되는지 검증

`WEBHOOK_TARGETS_JSON` 예시:

```json
[
    {
        "name": "discord-main",
        "url": "https://discord.com/api/webhooks/...",
        "format": "discord"
    },
    {
        "name": "telegram-main",
        "url": "https://api.telegram.org/bot<token>/sendMessage",
        "format": "telegram",
        "chat_id": "123456789"
    },
    {
        "name": "ops-custom",
        "url": "https://example.com/hook",
        "format": "custom",
        "method": "POST",
        "headers": {
            "Authorization": "Bearer YOUR_TOKEN"
        },
        "body": {
            "event": "{{event}}",
            "library": "{{library_name}}",
            "count": "{{new_books_count}}",
            "titles": "{{sample_titles_csv}}"
        },
        "success_path": "ok"
    }
]
```

`success_path`를 설정하면 응답 JSON에서 해당 경로가 truthy일 때만 성공으로 판정합니다.
(예: `ok`, `result.success`)

---

## 7. 구현 예시 (간단)

아래 두 예시는 AI/사람 모두가 복사해 바로 실행하기 쉬운 최소 샘플입니다.

### 예시 A: 검색형 메타데이터 플러그인 (최소)

```python
# -*- coding: utf-8 -*-
from plugins.metadata.base import BaseMetadataProvider


class DemoSearchMetadataProvider(BaseMetadataProvider):
    id = "demo_search"
    name = "Demo Search"
    is_searchable = True
    config_schema = []

    def search(self, db_type, query):
        q = str(query or '').strip()
        if not q:
            return {'success': True, 'items': []}
        return {
            'success': True,
            'items': [
                {
                    'title': q,
                    'author': 'Unknown',
                    'publisher': '',
                    'summary': 'Demo search result',
                }
            ]
        }

    def apply(self, db_type, book_id, item_data):
        # 실제 플러그인은 게이트웨이로 books UPDATE 처리
        return True, 'demo applied'
```

### 예시 B: 대시보드 위젯 플러그인 (최소)

```python
# -*- coding: utf-8 -*-
import json
from plugins.metadata.base import BaseMetadataProvider


class MyWidgetMetadataProvider(BaseMetadataProvider):
    id = "my_widget"
    name = "My Widget"
    is_searchable = False
    config_schema = [{"key": "API_KEY", "label": "API Key", "type": "text", "required": True}]
    update_manifest = {
        "enabled": True,
        "provider": "github-raw",
        "raw_base_url": "https://raw.githubusercontent.com/<org>/<repo>/<branch>/plugins/metadata/my_widget",
        "files": ["my_widget.py", "__init__.py", "VERSION"],
        "version_file": "VERSION",
        "version_key": "plugin version",
        "show_sample_update_button": True,
    }
    dashboard_widget = {
        "title": "My Widget",
        "subtitle": "Demo",
        "provider": "My API",
        "icon": "fa-solid fa-puzzle-piece",
        "limit": 10,
    }

    def search(self, db_type, query):
        return []

    def apply(self, db_type, book_id, item_data):
        return False, "대시보드 전용 플러그인입니다."

    def _fetch_items(self, db_type, limit=10):
        return {'success': True, 'items': []}

    def get_dashboard_data(self, db_type, limit=10):
        return self._fetch_items(db_type, limit=limit)
```

업데이트 지원 플러그인이라면 위 예시처럼 `update_manifest`를 클래스 내부에 선언하고,
`VERSION` 파일에 `"plugin version"` 키를 함께 유지하십시오.

### 플러그인 DB 게이트웨이 (권장)

플러그인에서 `import database`로 직접 연결하지 말고, 베이스 헬퍼를 사용하십시오.

- `self.get_db_gateway(db_type)`
- `self.get_plugin_config(db_type, default={})`

게이트웨이 주요 메서드:

- `fetch_one(query, params=())`
- `fetch_all(query, params=())`
- `execute(query, params=())`
- `execute_many(query, seq_of_params)`
- `transaction()`
- `get_setting(key, default=None)` / `set_setting(key, value)`

`db_type`은 `general`, `adult`, `audiobook`, `video` 넷 중 하나여야 합니다(빈 값·`None`은 `general`). BookOasis 3.2.2부터 그 밖의 값(대소문자 다름, 오타 포함)은 쿼리할 때 `database.InvalidDbTypeError`(`ValueError` 하위)가 납니다. 예전 SQLite는 모르는 값을 조용히 일반 DB로 처리했지만 MariaDB에서는 원래 실패했습니다. 코어가 훅에 넘기는 `db_type`을 그대로 쓰면 영향이 없습니다.

> **오류 문구 (3.2.2+)**: 코어 플러그인 라우트(검색·적용·위젯·컨텍스트 메뉴 등)가 플러그인 예외를 받으면, `ValueError`의 문구만 화면에 그대로 보여 주고 나머지 예외는 일반 문구("서버에서 요청을 처리하지 못했습니다…")로 바꿉니다. 원문은 서버 로그의 `[API-ERROR]` 줄에 남습니다. 사용자에게 보여 줄 안내는 `ValueError("...")`로 던지거나 `{'success': False, 'error': '...'}`로 돌려주세요.

예시:

```python
def _get_api_key(self, db_type):
    cfg = self.get_plugin_config(db_type, default={})
    return cfg.get("API_KEY")

def _count_books(self, db_type):
    gateway = self.get_db_gateway(db_type)
    row = gateway.fetch_one("SELECT COUNT(*) AS cnt FROM books WHERE COALESCE(is_deleted, 0) = 0")
    return int((row["cnt"] if row else 0) or 0)
```

### 카테고리별 최근 추가 도서 (3.2.4+)

홈 위젯처럼 "카테고리 하나의 최근 추가 N권"이 필요하면 아래 모양으로 조회하십시오. `books(library_id, created_at)` 인덱스(`idx_books_library_created`, SQLite·MariaDB 공통)가 있어서, 카테고리가 커도 정렬 없이 앞의 N권만 읽습니다(실측: 6만 권 카테고리에서 약 170ms → 1ms 미만).

```python
rows = gateway.fetch_all(
    "SELECT id, title, cover_image, created_at FROM books "
    "WHERE library_id = ? AND COALESCE(is_deleted, 0) = 0 "
    "ORDER BY created_at DESC, id DESC LIMIT ?",
    (library_id, 20),
) or []
```

- **`id DESC`를 꼭 붙이십시오.** 한 번의 스캔으로 들어온 책은 `created_at`이 같은 경우가 많아서, 빼면 같은 시각의 책 순서가 실행마다 달라질 수 있습니다.
- 정렬 키를 `created_at`이 아닌 식(`COALESCE(created_at, ...)`, `DATE(created_at)` 등)으로 감싸면 인덱스를 쓰지 못하고 카테고리 전체를 정렬합니다.
- 여러 카테고리를 한꺼번에(`library_id IN (...)`) 최신순으로 받으면 이 인덱스의 효과가 없습니다. 카테고리마다 따로 조회하십시오.

### 카테고리 속성 읽기 (`content_kind`, 분류 기준)

카테고리(라이브러리)에는 관리자가 지정한 **속성**(만화·도서·잡지 등)이 있어서, 여러 카테고리에 걸쳐 검색·매칭하는 플러그인(예: 연관작품)이 "같은 제목이지만 어느 종류의 카테고리인지"를 구분하는 기준으로 쓸 수 있습니다. 코어는 값을 저장·노출하기만 합니다.

- **저장 위치:** `libraries.content_kind`(코드 문자열, 기본 `'unspecified'`)와, 종류 목록 `library_kinds(code, name, is_builtin, sort_order)`. 세션(DB)마다 별도입니다.
- **HTTP:** `GET /api/media/libraries` 응답의 `libraries[].content_kind`·`content_kind_name`, 최상위 `kinds`.
- **코드 계약(추가만 가능):**
  - 기본 코드 `manga`·`novel`·`book`·`magazine`은 일반·성인 DB에서 삭제되지 않으며 의미가 고정됩니다(표시 이름은 관리자가 바꿀 수 있으니 이름이 아니라 **코드**로 판단하십시오).
  - 관리자가 추가한 코드는 그 설치에서만 의미가 있습니다. **모르는 코드는 불투명 문자열로 취급**하고(같은 코드끼리만 "같은 종류"), 값이 `unspecified`이거나 비어 있으면 미지정으로 처리하십시오.
  - 기본 종류가 없는 DB(오디오북·영상)나 아직 지정하지 않은 카테고리가 있을 수 있으므로, 속성이 없다고 실패하지 말고 지정된 경우에만 분류에 활용하십시오.

```python
def _library_kinds(self, db_type):
    gateway = self.get_db_gateway(db_type)
    rows = gateway.fetch_all("SELECT id, content_kind FROM libraries") or []
    return {row["id"]: row["content_kind"] for row in rows}

# 같은 제목의 후보 중 만화 카테고리에 속한 것만 고르기
kinds = self._library_kinds(db_type)
manga_candidates = [c for c in candidates if kinds.get(c["library_id"]) == "manga"]
```

### 플러그인 캐시 (Redis, 권장)

외부 API를 매번 다시 호출하지 않도록, 코어가 이미 구성해둔 Redis를 재사용할 수 있는
캐시 헬퍼를 제공합니다. `import redis`로 직접 연결하지 말고 아래 메서드를 사용하십시오
— 플러그인 ID로 자동 네임스페이스가 분리되고, Redis가 설정/연결되어 있지 않은 배포에서는
자동으로 캐시 미스(`None`/`False`)로 동작해 항상 원본 조회로 안전하게 폴백됩니다.

- `self.cache_get(key)` → 값(문자열) 또는 `None`
- `self.cache_set(key, value, ttl=None)` → 성공 시 `True` (`ttl`은 초 단위 만료 시간)
- `self.cache_delete(key)` → 성공 시 `True`

값은 문자열만 저장할 수 있으므로, 구조화된 데이터는 `json.dumps`/`json.loads`로 직접
직렬화·역직렬화하십시오.

```python
import json

def get_dashboard_data(self, db_type, limit=10):
    cache_key = f"ranking:{db_type}:{limit}"
    cached = self.cache_get(cache_key)
    if cached:
        items = json.loads(cached)
    else:
        items = self._fetch_from_external_api(limit)  # 무거운 외부 호출
        self.cache_set(cache_key, json.dumps(items), ttl=300)  # 5분 캐시
    return {"success": True, "items": items}
```

`sample_plugins/metadata/pixiv_ranking/pixiv_ranking.py`의 `get_dashboard_data()`에
실제 적용 예시가 있습니다(위젯이 열릴 때마다 Pixiv 랭킹을 다시 긁던 것을 5분 캐시로 개선).

### 관리자 알림 문제 카드 (`report_problem` / `resolve_problem`, 선택)

플러그인이 "관리자가 알아야 하는 문제"(토큰 만료, 외부 API 한도 초과, 특정 도서 처리 실패 등)를 상단 🔔 알림의
**문제 카드**로 올릴 수 있습니다. 로그에만 남기면 관리자는 모릅니다 — 이 헬퍼를 쓰면 코어 문제 카드와 같은
자리·같은 모양으로 보이고, 다음에 성공하면 자동으로 사라집니다.

```python
# 실패했을 때 (같은 code·대상으로 다시 부르면 새 줄 없이 횟수만 늘어남)
if hasattr(self, "report_problem"):            # 구버전 코어 대비 기능 감지
    self.report_problem(
        "token_expired",                        # 플러그인 안에서만 유일하면 됨 (영문/숫자/_ . -, 64자)
        severity="action_required",             # notice(기본, 참고) / action_required(빨간 점)
        title="Spotify 계정 연결 만료",          # 문구는 플러그인이 직접 제공
        detail="[다시 연결]을 눌러 계정을 다시 연결하세요.",
        db_type=db_type,
        target_type="system", target_id=None,   # 선택: book / series / library / system(기본)
        action_id="spotify_oauth_start",        # 선택: 버튼 → run_context_menu_action(db_type, action_id, context)
        action_label="다시 연결",
        message=str(error),                     # 선택: 원문 오류 (보관용)
    )

# 다음에 성공했을 때 (열린 문제가 없으면 아무것도 안 함 - 매번 불러도 됨)
if hasattr(self, "resolve_problem"):
    self.resolve_problem("token_expired", db_type=db_type)
```

| 항목 | 규칙 |
| :--- | :--- |
| 저장 코드 | 코어가 `<plugin id>:<code>`로 저장, 출처는 `plugin:<plugin id>` → 다른 플러그인·코어 코드와 겹치지 않음 |
| 카드 묶음 | 플러그인 x 코드 1장 (`group_key = plugin:<id>\|<code>\|-`). 카드 제목 앞에는 **플러그인 이름이 항상** 붙음 |
| 대상 | `target_type="book"` + `target_id=book_id`면 코어가 시리즈/카테고리/경로를 채워 카드 안에서 시리즈별로 묶고 도서 줄에 [진단]을 붙임 |
| 조치 버튼 | 새 API 없음. 기존 액션 RPC(`/api/media/context-menu/book/plugins/action`)로 `run_context_menu_action`이 불림. `context = {source: "problem_card", group_key, problem_code, target_type?, target_id?, book_id?}`. 결과에 `open_url`이 있으면 새 탭으로 엶 |
| 노출 | **관리자만** (개인 알림 통로로 쓰지 않음). 관리자는 [알고 있음]으로 숨길 수 있고, 새 대상이 생기면 다시 보임 |
| 상한 | 플러그인별 열린 문제 **1,000건**. 넘으면 마지막 발생이 오래된 것부터 해결 처리 |
| 정리 | 플러그인을 **끄면** 열린 문제는 해결 처리. 서버 시작 시 꺼졌거나 폴더가 지워진 플러그인의 문제도 정리 |
| 대량 판정 | 스캐너 전용 규칙(한 스캔 20% AND 20건)은 플러그인 문제에 적용하지 않음 |
| 실패 처리 | 잘못된 인자·저장 실패여도 예외 없이 `False`만 반환 (플러그인 동작을 깨뜨리지 않음) |

실제 사용 예: `sample_plugins/metadata/spotify_mood/spotify_mood.py` — 사용자 토큰 갱신이 거절되면
`token_expired` 카드(조치 필요, [다시 연결])를 올리고, 갱신 성공·재연결·연결 해제 시 해결합니다.
설계 배경: `docs/plan_unified_notification_queue.md` 3장 "결정: 플러그인 문제 카드 계약".

### 음악 앨범 정보 조회 (`lookup_music_album`, 선택)

오디오북 세션의 **'음악' 속성 카테고리**에서 앨범 폴더에 `album.yaml`이 없으면, 코어가 스캔 뒤 백그라운드로
이 계약을 구현한 플러그인에게 앨범 정보를 물어봅니다. 플러그인은 외부 서비스에서 찾아 돌려주기만 하고,
저장과 화면 표시는 코어가 합니다.

```python
def lookup_music_album(self, db_type, context):
    # context = {'folder_name': '[2019] [정규] Momentary Sixth Sense [MQA]',
    #            'artist': 'あいみょん',          # 곡 태그로 정한 앨범 아티스트 (없으면 '')
    #            'track_titles': ['...', ...],    # 앞쪽 곡 제목 몇 개
    #            'track_count': 12}
    return {'artist': 'Aimyon', 'year': '2019', 'genres': ['J-Pop'],
            'cover_url': 'https://.../600x600bb.jpg', 'source_url': 'https://music.apple.com/...',
            'summary': None}                      # 아는 것만. 못 찾으면 None
```

| 항목 | 규칙 |
| :--- | :--- |
| 감지 | 베이스 클래스의 기본 구현(`None` 반환)을 **오버라이드한** 활성 플러그인만 부름 |
| 대상 | 음악 카테고리 앨범 중 발매일·소개가 비어 있는 것(= album.yaml 정보 없음). 모음집(앨범 아티스트 없음 + 곡 아티스트 여러 명)은 묻지 않고 건너뜀 |
| 주기 | 10분마다 최대 20개 앨범, **앨범 사이 5초** 쉼 (무료 API의 분당 제한 고려) |
| 한 번만 | 결과(찾음/못 찾음/건너뜀)를 `audiobook_music_lookups`에 기록하고 다시 묻지 않음. 예외를 내면 기록하지 않고 다음 주기에 다시 물음. 플러그인이 하나도 없으면 아무것도 기록하지 않음 |
| 표시 | 앨범의 **빈 칸에만** 보임: 아티스트, 소개, 커버(폴더 이미지와 곡 내장 아트가 모두 없을 때). 스캔 결과를 덮어쓰지 않음 |
| 여러 플러그인 | 결과를 먼저 준 플러그인을 씀 (`source`에 플러그인 id 기록) |
| 실패 처리 | 작업 전체가 실패하면 관리자 알림에 "백그라운드 작업 실패"(음악 앨범 정보 조회)로 보임 |

실제 사용 예: `sample_plugins/metadata/music_itunes/music_itunes.py` — iTunes Search API(키 불필요)로 앨범을 찾고,
한글/일본어 아티스트 이름은 스토어 표기 후보(앤디 → ANDY, あいみょん → Aimyon)로 맞춥니다. 같은 제목이라도 다른
가수의 앨범은 받지 않습니다. 기본 스토어는 US입니다(KR 스토어는 앨범 검색 결과가 없음).

---

## 8. 등록 및 활성화

1. 플러그인 폴더/파일을 `plugins/metadata/` 아래에 추가합니다.
2. 서버를 재시작합니다.
3. 웹 UI의 환경설정 > 플러그인 설정에서 플러그인을 활성화합니다.
4. 설정값 입력 후 저장합니다.
5. `is_searchable=True`이면 수동 메타데이터 검색 모달에 노출됩니다.
6. `dashboard_widget` + `get_dashboard_data()`를 구현하면 대시보드에 자동 노출됩니다.

---

## 9. 통계 플러그인 예시 (동일 요구사항)

예시 플러그인: `sample_plugins/metadata/stats_dashboard/stats_dashboard.py`

대시보드 노출 항목:

1. 총계: 시리즈 수/도서수
2. 읽은 도서 수(100% 완독 기준): 이번주 00권 / 이번달 00권
3. 신규 추가 수: 이번주 00권 / 이번달 00권

구현 포인트:

- `dashboard_widget`를 정의하여 위젯 카드를 노출
- `get_dashboard_data()`가 위 3개 통계를 `items`로 반환 (주간/월간 동시 집계)
- 코어 수정 없이 플러그인 내부 SQL/로직만으로 확장

참고:

- 이 통계 항목(총계/주간/월간)은 플러그인에서 정의하는 영역입니다.
- 코어는 공통 계약(`dashboard_widget`, `get_dashboard_data`)만 사용하므로, 항목 변경 시 코어 수정이 필요하지 않습니다.

---

## 10. 🌐 외부 도메인 웹뷰 & 다운로드 API

플러그인이 외부 사이트를 앱 내에서 보여주거나, 외부 URL의 파일을 라이브러리로 다운로드해야 할 때 쓰는 코어 제공 API입니다.

> ⚠️ **`window.BookOasisPlugin`이 플러그인에 대한 유일한 공식 계약입니다.** 아래 나열된 함수 외에 `window` 전역에서 다른 코어 함수(예: 특정 뷰 전환 함수)가 우연히 접근 가능하더라도, 이는 문서화되지 않은 내부 구현 세부사항이며 사전 공지 없이 이름이 바뀌거나 동작이 변경되거나 제거될 수 있습니다. 필요한 기능이 `window.BookOasisPlugin`에 없다면 직접 다른 전역을 찾아 쓰지 말고 이슈로 요청해주세요.

**책임 소재**: BookOasis는 어떤 외부 도메인도 기본 제공/추천하지 않습니다. 이 API는 **관리자가 [설정 > 외부 도메인] 탭에서 등록한 화이트리스트(서버 전체 공용)**에 있는 도메인에 대해서만 동작합니다. 플러그인이 임의로 화이트리스트를 추가/우회할 수 없으며, 어떤 도메인을 등록하고 무엇을 하는지는 전적으로 등록한 관리자의 책임입니다. 도메인을 등록하면 그 도메인으로의 GET 읽기뿐 아니라 아래 POST 바디 릴레이(라이선스 요청 등)도 함께 허용된다는 점을 관리자가 인지하도록 안내에 반영하십시오.

### `window.BookOasisPlugin.openWebview(url)`

서버 프록시를 통해 URL을 가져와 앱 내 모달(iframe)로 표시합니다.

```js
window.BookOasisPlugin.openWebview('https://example.com/some-page');
```

- 호스트가 화이트리스트에 없으면 안내 토스트만 뜨고 아무 것도 열리지 않습니다. **정확 매칭**이라 `example.com`만 등록해도 `www.example.com`은 별개 호스트로 취급되어 거부됩니다 — 서브도메인까지 포함하려면 `*.example.com` 형태(와일드카드)로 등록해야 합니다.
- 서버가 SSRF 방어(사설/루프백 IP 차단, 리다이렉트 재검증, 응답 크기 제한 15MB)를 수행하므로 화이트리스트에 있어도 일부 요청은 거부될 수 있습니다.
- 응답이 HTML이면 `<base href="원본사이트">`를 자동 주입해 상대경로 이미지/CSS/JS/링크가 프록시가 아닌 원본 사이트 기준으로 풀리도록 합니다. 완전한 자산 재작성기는 아니라서(예: 인라인 `style="background:url(...)"`) 무거운 SPA는 여전히 깨질 수 있습니다.

### `window.BookOasisPlugin.downloadToLibrary(url, { libraryId, dbType, folder })`

URL의 파일을 다운로드해 선택한 라이브러리 물리 경로에 저장하고, 스캐너로 즉시 임포트합니다.

```js
window.BookOasisPlugin.downloadToLibrary('https://example.com/book.epub', {
  libraryId: 12,
  dbType: 'general', // 생략 시 'general'
  folder: '나 혼자 레벨업' // 선택: 라이브러리 루트 아래 하위 폴더('작가/시리즈'처럼 4단계까지)
});
```

- 화이트리스트 검증 + SSRF 방어(응답 크기 제한 500MB)를 거칩니다.
- 호출한 사용자가 대상 라이브러리에 접근 권한이 없으면 실패합니다.
- 지원 확장자(`.zip .cbz .epub .pdf .txt`)가 아니면 파일은 저장되지만 도서로 임포트되지는 않습니다(`imported_as_book: false`).
- `folder`를 주면 그 하위 폴더에 저장하고(없으면 만듦) 그 폴더만 스캔합니다. 웹툰·연재물처럼 회차가 계속 쌓이는 경우 시리즈 이름을 넘기십시오 — 생략하면 루트에 저장되고, 루트가 커질수록 회차마다 스캔이 느려집니다. 파일명에 못 쓰는 문자는 `_`로 바뀌고, `..`(`folder_traversal`), 5단계 이상(`folder_too_deep`), 루트 밖을 가리키는 경로(`folder_outside_root`)는 400으로 거부됩니다.
- 반환값(Promise)은 `{ success, filename, folder, imported_as_book, warning?, scan_error? }` 형태입니다(`folder`는 실제 저장된 루트 기준 상대 경로, 루트면 빈 문자열).

### `window.BookOasisPlugin.getProxyUrl(url)` / `getStreamProxyUrl(url)`

모달을 띄우지 않고 URL 하나를 직접 `fetch()`하거나 `<video>`/`hls.js`/`mpegts.js`에 넘기고 싶을 때 쓰는 저수준 API입니다. 둘 다 화이트리스트 검증 후 프록시 URL 문자열(`Promise<string|null>`)을 돌려주며, 화이트리스트에 없으면 토스트로 안내하고 `null`을 반환합니다.

```js
const proxyUrl = await window.BookOasisPlugin.getProxyUrl('http://example.com/data.json');
if (proxyUrl) {
  const res = await fetch(proxyUrl);
  // ...
}

// 실시간 스트림(HLS 등) 재생용
const streamUrl = await window.BookOasisPlugin.getStreamProxyUrl('http://example.com/live/index.m3u8');
if (streamUrl) hls.loadSource(streamUrl); // 또는 videoEl.src = streamUrl
```

- **`getProxyUrl`** → `/api/webview/proxy` 경유. 응답 전체를 서버가 메모리에 캡(15MB)해서 반환하는 방식이라 텍스트/JSON/작은 파일용입니다. `openWebview()`가 내부적으로 쓰는 것과 동일한 프록시입니다.
- **`getStreamProxyUrl`** → `/api/webview/hls-proxy` 경유. `.m3u8` 플레이리스트는 서버가 받아서 안의 세그먼트/키 URL을 전부 프록시 경유로 재작성해 돌려주고, 세그먼트(`.ts` 등) 요청은 버퍼링 없이 그대로 스트리밍 pass-through됩니다. `Range` 헤더도 업스트림에 전달됩니다. https로 서빙되는 페이지에서 http 스트림을 재생할 때(mixed-content 회피)나 대상 서버가 CORS를 열어주지 않을 때 이 함수를 쓰십시오. 응답 크기 제한이 없으므로(라이브 스트림 전제) 일반 파일 다운로드에는 쓰지 마십시오 — 그 경우 `getProxyUrl` 또는 `downloadToLibrary`를 쓰십시오.

두 함수 모두 실제 네트워크 요청 전에 클라이언트 캐시로 화이트리스트를 먼저 확인해 왕복 없이 빠르게 안내하지만, 최종 검증은 항상 서버가 다시 수행합니다.

**바디가 있는 POST가 필요한 경우** (DASH/Widevine DRM 라이선스 요청 등, 브라우저에서 직접 POST하면 CORS로 막히는 외부 API): 두 함수가 돌려주는 URL은 그냥 문자열이므로, 받은 URL로 직접 `fetch()`를 POST로 호출하면 됩니다 — 별도의 전용 헬퍼 함수는 없습니다.

```js
const licenseProxyUrl = await window.BookOasisPlugin.getStreamProxyUrl('https://license.example.com/widevine');
if (licenseProxyUrl) {
  const res = await fetch(licenseProxyUrl, {
    method: 'POST',
    headers: { 'Content-Type': 'application/octet-stream' },
    body: licenseRequestBytes, // Widevine/PlayReady 라이선스 요청 바이너리
  });
  const licenseResponseBytes = await res.arrayBuffer();
}
```

- 서버는 요청 바디를 그대로 대상 URL로 릴레이하고 응답을 캐시/재작성 없이 그대로 돌려줍니다(`/api/webview/proxy`, `/api/webview/hls-proxy` 둘 다 지원, 구현 공유).
- 요청 바디는 **256KB**, 응답 바디는 **1MB**로 캡됩니다 — 큰 파일 업로드/다운로드 용도가 아니라 라이선스 요청처럼 작은 페이로드 전제입니다.
- 요청 시 `Content-Type` 헤더를 지정하면 그대로 업스트림에 전달됩니다.
- GET과 동일하게 화이트리스트 + SSRF 방어(사설 IP 차단, 리다이렉트 매 hop 재검증)를 통과해야 합니다.

### `window.BookOasisPlugin.getCachedImageUrl(url)`

방송사 로고, 아티스트 썸네일, 팟캐스트 아트워크처럼 **소스마다 도메인이 제각각인 외부 이미지**를 `<img src>`에 바로 넣을 수 있는 로컬 캐시 URL 문자열로 바꿔줍니다. 위 두 함수와 달리 **화이트리스트 등록이 필요 없습니다** — 이미지는 실행 가능한 콘텐츠가 아니라 위험도가 낮고, 소스가 도메인 단위로 등록을 요구하기엔 너무 다양하기 때문입니다(서버는 대신 사설/루프백 IP만 차단합니다). 동기 함수라 `await` 없이 바로 씁니다.

```js
const img = document.createElement('img');
img.src = window.BookOasisPlugin.getCachedImageUrl(channel.logo) || '/static/img/fallback.png';
```

- `/api/webview/logo-cache` 경유. 서버가 **최초 1회만** 원본을 받아 WebP로 변환해 로컬에 캐싱하고(캐시 키 = URL의 MD5 해시), 이후 동일 URL 요청은 로컬 파일을 그대로 서빙합니다 — 매번 원본 CDN에 다시 요청하지 않습니다.
- 응답 크기는 2MB로 캡됩니다(로고/썸네일 전제). 일반 사진/도서 표지 등 큰 이미지에는 적합하지 않습니다.
- `url`이 비어있거나 `http(s)`가 아니면(원본 소스의 `"None"` 같은 placeholder 문자열 포함) `null`을 반환하므로, 항상 폴백 아이콘/이미지를 준비해두십시오.
- M3U/IPTV 플레이어뿐 아니라 mp3/팟캐스트 플레이어의 앨범 아트, RSS 리더의 파비콘 등 "여러 외부 도메인에서 자잘한 이미지를 긁어와야 하는" 모든 플러그인에 재사용할 수 있습니다.

플러그인 Python 백엔드에서 직접 다운로드/프록시 로직을 새로 구현할 필요 없이 위 API들을 재사용하십시오. 실제 사용 예시는 아래 참조 구현을 확인하십시오.

### 참조 구현: `gutenberg_browser` 샘플 플러그인

- 경로: `sample_plugins/metadata/gutenberg_browser/`
- `category_tab`으로 사이드바 1등 시민 메뉴 등록 + `index.html`/`script.js`에서 `openWebview()`(Project Gutenberg 웹사이트 열기)와 `downloadToLibrary()`(입력한 URL을 선택한 라이브러리로 다운로드) 두 API를 모두 시연합니다.
- 라이브러리 목록은 `GET /api/media/libraries?type=general`로 조회해 `<select>`를 채우는 방식을 참고하십시오.

---

## 11. 🔗 구글 드라이브 복사/뷰-복사 연동 API (실험적)

`DEVELOP=true` 환경에서만 노출되는 실험적 API입니다. 관리자 세션(`admin_required`)이 필요하므로, 카테고리 레벨 플러그인의 `index.html`/`script.js`에서 `fetch()`로 직접 호출하면 됩니다(같은 오리진이라 별도 인증 코드 없이 세션 쿠키가 자동으로 실립니다) — §7의 하이라이트 REST API와 동일한 사용 패턴입니다.

이 영역은 서로 다른 두 기능으로 나뉘어 있습니다.

1. **일괄 복사(`/api/gdrive-copy/*`)** — 카테고리와 무관하게 리모트+저장 폴더+공유 링크만으로 폴더 전체를 미리 복사하는 독립 동작 (기존 "Drive에서 복사해오기" 모달이 쓰는 것과 동일한 API).
2. **책 단위 사전복사/뷰-복사(`/api/gdrive-view-copy/*`)** — gdrive 공유 카테고리의 책을 열 때마다 그 1권만 자동 복사하는 기존 뷰어 흐름을, 뷰어를 열지 않고도 조회/트리거할 수 있게 여는 API.

**포맷 범위(제약사항)**: 책 단위 사전복사는 **일반/성인 서재의 `zip`/`cbz`, `epub`, `txt`, `pdf` 도서에만** 적용됩니다. 오디오북과 영상 강좌는 해당하지 않습니다 — 각자 별도 스캐너/스트리밍 파이프라인을 쓰고 있어 gdrive 공유 링크를 아예 인식하지 못합니다(카테고리 생성 자체는 막혀있지 않지만, 그런 카테고리는 스캔 결과가 0권으로 조용히 끝납니다). `/api/gdrive-view-copy/*`를 오디오북/영상 `db_type`으로 호출해도 항상 `not_applicable`/빈 목록만 돌아옵니다.

### 11.1 일괄 복사 API

| 엔드포인트 | 메서드 | 설명 |
| :--- | :--- | :--- |
| `/api/gdrive-copy/remotes` | GET | 쓰기 가능한 rclone Drive 리모트 목록 (`{success, remotes: [{name, usable}, ...]}`) |
| `/api/gdrive-copy/validate` | POST | `{remote, dest_path}` — 목적지 접근 가능 여부 검증 |
| `/api/gdrive-copy/detect-mount-root` | POST | `{type, remote, physical_path?, rclone_rc_url?}` — 이 리모트의 로컬 마운트 루트 자동 감지 |
| `/api/gdrive-copy/start` | POST | `{type, remote, dest_local_path, rclone_rc_url?, source_links}` — 복사 작업을 큐에 등록하고 즉시 반환 (진행 상태는 스캐너 큐 상태 API로 별도 확인) |

### 11.2 책 단위 사전복사/뷰-복사 API

| 엔드포인트 | 메서드 | 설명 |
| :--- | :--- | :--- |
| `/api/gdrive-view-copy/libraries?type=<db_type>` | GET | gdrive 공유 링크가 포함된 카테고리 목록. 각 항목: `{id, name, gdrive_copy_remote, gdrive_view_local_mirror_path, configured}` (`configured`는 리모트+마운트 루트가 둘 다 채워졌는지) |
| `/api/gdrive-view-copy/status?type=<db_type>&book_id=<id>` | GET | 실제 복사를 트리거하지 않는 순수 조회. `status`는 `not_applicable`(gdrive 책 아님) / `not_copied`(아직 복사 안 됨) / `copied` / `unsupported` 중 하나, `copied`면 `local_path`/`updated_at`도 함께 반환 |
| `/api/gdrive-view-copy/prefetch` | POST | `{type, book_id}` — 뷰어를 열지 않고 그 책 1권을 미리 복사(코어의 `resolve_viewable_path()`를 그대로 재사용하므로 락/TTL/미지원 판정 등 뷰어 경로와 완전히 동일한 규칙 적용). 동기 호출이며 내부에 최대 수 초의 VFS 가시성 폴링이 포함되므로, 여러 권을 미리 당겨두려는 플러그인은 book_id별로 순차 호출해야 합니다 |

예시 — "이 카테고리의 안 읽은 책을 미리 복사해두기" 같은 플러그인의 핵심 로직:

```javascript
// plugins/metadata/my_gdrive_plugin/script.js
async function prefetchLibrary(dbType, libraryId, bookIds) {
  for (const bookId of bookIds) {
    const res = await fetch('/api/gdrive-view-copy/prefetch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ type: dbType, book_id: bookId }),
    });
    const data = await res.json();
    console.log(`[MyPlugin] book ${bookId}:`, data.resolved_locally ? '복사 완료' : '아직 대기/실패');
  }
}
```

주의:

- 두 기능 모두 `.env`의 `DEVELOP=true` 게이트를 그대로 따릅니다 — 운영자가 이 플래그를 켜지 않은 서버에서는 위 엔드포인트가 전부 404를 반환합니다.
- `/api/gdrive-view-copy/prefetch`는 실제 Drive API 호출(서버사이드 `files.copy`)을 유발하므로, 무분별하게 대량의 책을 한꺼번에 prefetch하는 플러그인은 서버의 `GDRIVE_API_KEY`(설정된 경우) 또는 원본 공유 파일의 다운로드 어뷰즈 쿼터를 소진시킬 위험이 있습니다 — 사용자가 명시적으로 트리거한 소규모 배치(예: "이 시리즈만" 수십 권 단위)로 제한하는 것을 권장합니다.

---

## 12. 🤖 플러그인에서 LLM(AI 모델) 연동하기 (가이드)

커뮤니티에서 자주 나오는 질문: "플러그인이 LLM(ChatGPT/Claude/로컬 Ollama 등)을 붙일 수 있나?" —
**됩니다, 그것도 코어 변경 없이 지금 당장.** 플러그인 파이썬 코드는 일반 서버사이드 코드와
동일하게 아웃바운드 네트워크 접근 권한을 그대로 가지고 있습니다(`naver_book`, `spotify_mood`
같은 기존 샘플이 이미 외부 REST API를 `requests`로 직접 호출하는 것과 같은 성격).

이 문서는 **코어가 제공하는 기능이 아니라 패턴 가이드**입니다 — 코어는 특정 LLM 벤더나
공용 API 키를 대신 관리해주지 않습니다. 이유: 사용하는 모델·제공자·과금 방식이 운영자마다
전부 다르고(OpenAI, Anthropic, 로컬 Ollama/LM Studio, OpenRouter 등), 코어가 하나의 공용
연결을 관리하기 시작하면 "어느 플러그인까지 그 연결을 쓰게 허용할지", "토큰 비용을 어떻게
나눌지" 같은 운영 책임이 코어로 넘어옵니다. 그래서 **각 플러그인이 자기 API 키/엔드포인트를
`config_schema`로 직접 관리**하는 것을 권장 패턴으로 둡니다.

참고로 위 "서브프로세스 실행 차단"(2장 보안 제약 사항)은 `subprocess`/`os.system`류 프로세스
실행만 막을 뿐 일반 HTTP 요청과는 무관하고, `services/domain_whitelist_service.py`의 도메인
화이트리스트는 브라우저에서 여는 iframe 웹뷰 프록시 전용이라 플러그인 파이썬 코드가 서버에서
직접 보내는 요청에는 적용되지 않습니다 — 그래서 아래 예시가 별도 허가 없이 그대로 동작합니다.

### 12.1 권장 설정 스키마

```python
config_schema = [
    {"key": "LLM_PROVIDER", "label": "LLM 제공자", "type": "select", "default": "openai_compatible",
     "options": [
         {"value": "openai_compatible", "label": "OpenAI 호환 (OpenAI/Ollama/LM Studio/OpenRouter 등)"},
         {"value": "anthropic", "label": "Anthropic (Claude)"},
     ]},
    {"key": "LLM_BASE_URL", "label": "API 엔드포인트", "type": "text",
     "default": "https://api.openai.com/v1"},  # 로컬 Ollama라면 예: http://localhost:11434/v1
    {"key": "LLM_API_KEY", "label": "API 키", "type": "password", "required": False},  # 로컬 서버는 보통 불필요
    {"key": "LLM_MODEL", "label": "모델 이름", "type": "text", "default": "gpt-4o-mini"},
]
```

`LLM_BASE_URL`을 하드코딩하지 말고 항상 설정값으로 받으십시오 — 로컬 Ollama처럼 키가 필요 없는
제공자도 있고, 같은 OpenAI 호환 스펙이라도 사용자마다 실제 접속 주소가 다릅니다. 이 저장소는
공개 저장소이므로 실제 API 키를 기본값으로 박아두지 마십시오 — 위 예시처럼 빈 문자열/설명
텍스트만 기본값으로 두어야 합니다.

### 12.2 호출 헬퍼 (OpenAI 호환 + Anthropic 두 갈래로 충분)

프로바이더별 SDK를 전부 지원하려 하지 말고, **"OpenAI 호환 Chat Completions" 하나만 제대로
지원**하면 OpenAI 자체는 물론 Ollama(`/v1/chat/completions` 호환 모드), LM Studio, OpenRouter 등
상당수를 한 번에 커버합니다. Anthropic Messages API만 요청 바디 스펙이 달라서 분기 하나 더
둡니다.

```python
import requests


class MyLlmPoweredProvider(BaseMetadataProvider):
    # ... id/name/config_schema 등은 위 12.1 참고 ...

    def _call_llm(self, db_type, system_prompt, user_prompt):
        cfg = self.get_plugin_config(db_type, default={})
        provider = cfg.get("LLM_PROVIDER", "openai_compatible")
        model = cfg.get("LLM_MODEL") or "gpt-4o-mini"
        api_key = cfg.get("LLM_API_KEY") or ""
        base_url = (cfg.get("LLM_BASE_URL") or "https://api.openai.com/v1").rstrip("/")

        try:
            if provider == "anthropic":
                res = requests.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={
                        "x-api-key": api_key,
                        "anthropic-version": "2023-06-01",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model or "claude-3-5-haiku-latest",
                        "max_tokens": 1024,
                        "system": system_prompt,
                        "messages": [{"role": "user", "content": user_prompt}],
                    },
                    timeout=30,
                )
                res.raise_for_status()
                data = res.json()
                text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
                return {"success": True, "text": text}

            # OpenAI 호환 (OpenAI, Ollama, LM Studio, OpenRouter 등)
            headers = {"Content-Type": "application/json"}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            res = requests.post(
                f"{base_url}/chat/completions",
                headers=headers,
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
                timeout=30,
            )
            res.raise_for_status()
            data = res.json()
            text = data["choices"][0]["message"]["content"]
            return {"success": True, "text": text}
        except requests.RequestException as e:
            return {"success": False, "error": f"LLM 호출 실패: {e}"}
        except (KeyError, IndexError, TypeError) as e:
            return {"success": False, "error": f"LLM 응답 형식이 예상과 다릅니다: {e}"}
```

이 `_call_llm()`을 `run_context_menu_action()`의 액션 중 하나(예: `ai_feedback`)로 노출하면,
§6에서 설명한 "컨텍스트 메뉴 액션을 풀페이지 UI의 범용 RPC 채널로 재사용하는 패턴"과 그대로
합쳐져서 "이 텍스트에 대해 AI 피드백/요약/번역 받기" 같은 버튼을 만들 수 있습니다.

### 12.3 유의 사항

- **타임아웃을 반드시 지정**하십시오(`timeout=30` 등). LLM 호출은 수 초~수십 초가 걸릴 수 있고,
  타임아웃이 없으면 요청 스레드가 무한정 붙잡힐 수 있습니다.
- **사용자 콘텐츠를 그대로 전송하기 전에** 이 서버가 개인 홈서버라도, 프롬프트에 민감한 개인정보
  (실명, 주소 등)를 자동으로 섞어 넣지 않도록 주의하십시오 — 외부 LLM API로 나가는 데이터입니다.
- 응답 텍스트를 화면에 그대로 `innerHTML`로 꽂지 말고, HTML로 렌더링해야 한다면 2장의 "동적 데이터
  XSS 방어" 원칙대로 이스케이프하거나 필요한 최소 범위만 마크다운 렌더러를 통해 표시하십시오 —
  LLM 응답도 결국 신뢰할 수 없는 외부 입력입니다.
- `requirements.txt`로 공식 SDK(`openai`, `anthropic` 패키지 등)를 설치해 더 견고한 클라이언트를
  쓸 수도 있습니다 — 2장의 패키지 격리 규칙에 따라 해당 플러그인 전용 `libs/`에만 설치되며 코어
  라이브러리와 충돌하지 않습니다. 다만 대부분의 경우 위 예시처럼 `requests` 직접 호출만으로도
  충분합니다(추가 의존성이 없다는 것 자체가 배포/설치 실패 지점을 줄여줍니다).

---

## 💡 Tip: iframe 외부 연동 시 보안 제약 사항 안내
독립된 플러그인 화면에서 `<iframe>`을 사용해 외부 웹 서비스를 끌어오고자 할 때는 브라우저 보안 제약에 유의해야 합니다.

1. **X-Frame-Options / CSP 차단**:
   - `X-Frame-Options: SAMEORIGIN` 또는 `Content-Security-Policy` 헤더를 통해 자신들의 사이트가 타사 사이트에 프레임 형태로 삽입되는 것을 차단하는 사이트(예: Google, Naver 등)는 iframe으로 직접 로딩이 불가능합니다.
   - **해결 방안**: 직접 Proxy API를 구축할 필요 없이 위 §10의 `window.BookOasisPlugin.openWebview()`를 사용하십시오 — 프록시와 헤더 제거가 이미 구현되어 있습니다.
2. **Mixed Content 차단**:
   - BookOasis 웹 서비스가 SSL(HTTPS) 환경에서 제공되는 경우, iframe 내에 호출되는 주소 역시 반드시 `https://` 보안 통신 주소여야 합니다. `http://`로 시작하는 일반 주소는 브라우저 보안 규격(Mixed Content)에 의해 자동으로 로드가 완전 차단됩니다.
