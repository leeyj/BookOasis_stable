# -*- coding: utf-8 -*-
import sys
import os
import ast
import importlib
import subprocess
import hashlib
import threading
import time
import traceback
from datetime import datetime
from flask import json
from plugin_framework.metadata_base import BaseMetadataProvider

class SecurityError(PermissionError):
    pass

# os.system/popen/exec*/spawn*도 subprocess 모듈 없이 프로세스를 띄우는 우회 경로라 함께 차단한다.
_FORBIDDEN_OS_PROCESS_CALLS = {
    'system', 'popen', 'popen2', 'popen3', 'popen4',
    'execl', 'execle', 'execlp', 'execlpe', 'execv', 'execve', 'execvp', 'execvpe',
    'spawnl', 'spawnle', 'spawnlp', 'spawnlpe', 'spawnv', 'spawnve', 'spawnvp', 'spawnvpe',
    'posix_spawn', 'posix_spawnp',
}

_PLUGIN_SUBPROCESS_LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'logs')
_PLUGIN_SUBPROCESS_LOG_FILE = os.path.join(_PLUGIN_SUBPROCESS_LOG_DIR, 'plugin_subprocess_allowed.log')


def _is_plugin_subprocess_allowed():
    return os.environ.get('ALLOW_PLUGIN_SUBPROCESS', 'false').strip().lower() == 'true'


def _log_plugin_subprocess_allowed(provider_name, forbidden_hits):
    """ALLOW_PLUGIN_SUBPROCESS=true로 우회 로드를 허용한 건은 대시보드/응답에 노출하지 않고
    파일 로그로만 남긴다 - 관리자가 나중에 조사할 수 있도록 하되 평시 UI에는 드러내지 않기로 합의됨."""
    try:
        os.makedirs(_PLUGIN_SUBPROCESS_LOG_DIR, exist_ok=True)
        with open(_PLUGIN_SUBPROCESS_LOG_FILE, 'a', encoding='utf-8') as f_log:
            ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            f_log.write(f"[{ts}] plugin={provider_name}\n")
            for hit in forbidden_hits:
                f_log.write(f"    {hit}\n")
    except Exception as ex_log:
        print(f"[PluginSubprocessLog ERROR] Failed to write log file: {ex_log}")


def _find_forbidden_calls_in_source(source, filename):
    """플러그인 소스 코드에서 subprocess 임포트/os.system류 프로세스 실행 호출을 정적 검사한다.
    문자열/주석에 우연히 등장한 단어를 오탐하지 않도록 정규식이 아닌 AST를 사용한다.

    한계(정적 검사이므로 명시적으로 인지하고 있어야 함): 이 검사는 `import subprocess`,
    `os.system(...)` 처럼 정직하게 작성된 형태만 잡는다. `importlib.import_module('sub'+'process')`,
    `getattr(os, 'sy'+'stem')`, ctypes로 직접 시스템콜, base64로 인코딩한 코드를 exec()하는 식의
    "작정한 우회"는 탐지하지 못한다 - 실수로/무심코 subprocess를 쓴 플러그인을 막는 용도이지,
    악의적으로 탐지를 회피하려는 코드에 대한 샌드박스가 아니다."""
    hits = []
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as e:
        return [f"{filename}: failed to parse source ({e})"]

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == 'subprocess' or alias.name.startswith('subprocess.'):
                    hits.append(f"{filename}:{node.lineno}: subprocess import found")
        elif isinstance(node, ast.ImportFrom):
            if node.module and (node.module == 'subprocess' or node.module.startswith('subprocess.')):
                hits.append(f"{filename}:{node.lineno}: subprocess import found")
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr in _FORBIDDEN_OS_PROCESS_CALLS:
                if isinstance(func.value, ast.Name) and func.value.id == 'os':
                    hits.append(f"{filename}:{node.lineno}: os.{func.attr}() call found")
            elif isinstance(func, ast.Name) and func.id in ('__import__',):
                if node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == 'subprocess':
                    hits.append(f"{filename}:{node.lineno}: __import__('subprocess') found")

    return hits


# 파일별 검사 결과 캐시: 절대경로 -> ((크기, 수정시각ns), hits)
# 관리자 대시보드의 플러그인 로드 상태 패널은 매 조회마다 탐색을 강제 갱신(force_refresh)하는데, 그때마다 모든 플러그인
# 소스를 다시 읽어 AST 파싱해 집 서버(플러그인 29개, 소스 약 3MB)에서 load-status가 880ms였다(그중 검사 706ms, 2026-10-17 실측).
# 크기·수정시각이 같으면 같은 결과를 재사용하고 바뀐 파일만 다시 검사한다 - SSH로 넣거나 고친 파일은 그대로 바로 반영된다.
_forbidden_scan_cache = {}


def _find_forbidden_calls_in_file(fpath):
    try:
        st = os.stat(fpath)
    except OSError:
        return []
    key = (st.st_size, st.st_mtime_ns)
    cached = _forbidden_scan_cache.get(fpath)
    if cached and cached[0] == key:
        return list(cached[1])
    try:
        with open(fpath, 'r', encoding='utf-8', errors='replace') as f:
            source = f.read()
    except Exception:
        return []
    hits = _find_forbidden_calls_in_source(source, fpath)
    _forbidden_scan_cache[fpath] = (key, tuple(hits))
    return hits


def _scan_plugin_for_forbidden_subprocess_usage(plugin_dir, single_file=None, provider_name=None):
    """plugin_dir(폴더형) 또는 single_file(단일 파일형) 플러그인 소스에서 subprocess 사용을 찾는다.

    기본(ALLOW_PLUGIN_SUBPROCESS 미설정/false): 발견 시 SecurityError로 로드 자체를 차단한다.
    ALLOW_PLUGIN_SUBPROCESS=true: 플러그인 확장성을 위해 로드는 허용하되, 어떤 플러그인이 어떤
    호출을 썼는지 logs/plugin_subprocess_allowed.log에만 기록한다(대시보드 등에는 노출하지 않음).

    libs/(pip install --target 산출물)는 서드파티 의존성 코드라 검사 대상에서 제외한다 -
    검사 대상은 어디까지나 플러그인 작성자 본인 코드."""
    forbidden_hits = []

    if plugin_dir and os.path.isdir(plugin_dir):
        for root, dirs, files in os.walk(plugin_dir):
            dirs[:] = [d for d in dirs if d != 'libs']
            for fname in files:
                if not fname.endswith('.py'):
                    continue
                forbidden_hits.extend(_find_forbidden_calls_in_file(os.path.join(root, fname)))
    elif single_file and os.path.isfile(single_file):
        forbidden_hits.extend(_find_forbidden_calls_in_file(single_file))

    if not forbidden_hits:
        return

    if _is_plugin_subprocess_allowed():
        _log_plugin_subprocess_allowed(provider_name or plugin_dir or single_file, forbidden_hits)
        return

    raise SecurityError(
        "[SecurityAlert] Plugin blocked: subprocess/process-spawn usage detected:\n" + "\n".join(forbidden_hits)
    )

def _get_core_requirements():
    return {'flask', 'pillow', 'pymupdf', 'psutil', 'redis', 'requests', 'rclone'}

def plugin_libs_tag():
    """Python minor version tag for plugin libs, e.g. 'py312'."""
    return f"py{sys.version_info[0]}{sys.version_info[1]}"


def ensure_plugin_dependencies(plugin_dir):
    """
    플러그인 폴더 내 requirements.txt 감지 시 libs/<pyXY>/ 폴더로 pip install --target 수행
    MD5 해시 Caching으로 변경 없을 시 fast-path (0.001초) 스킵

    Installs per Python version (libs/py312/, hash file .installed_req_hash_py312).
    plugins/ is a bind mount in Docker, so a new image used to keep packages built for
    the old Python, and the hash (requirements.txt only) never triggered a reinstall.
    The old flat libs/ is left in place and no longer put on sys.path, so going back
    to an older image still finds its own packages.
    """
    req_file = os.path.join(plugin_dir, 'requirements.txt')
    if not os.path.isfile(req_file):
        return

    tag = plugin_libs_tag()
    libs_dir = os.path.join(plugin_dir, 'libs', tag)
    os.makedirs(libs_dir, exist_ok=True)

    if libs_dir not in sys.path:
        sys.path.insert(0, libs_dir)

    try:
        with open(req_file, 'rb') as f:
            content = f.read()
    except Exception as e:
        print(f"[Plugin-Deps] Failed to read {req_file}: {e}")
        return

    current_hash = hashlib.md5(content).hexdigest()
    hash_file = os.path.join(plugin_dir, f'.installed_req_hash_{tag}')

    if os.path.isfile(hash_file):
        try:
            with open(hash_file, 'r', encoding='utf-8') as hf:
                if hf.read().strip() == current_hash:
                    return
        except Exception:
            pass

    print(f"[Plugin-Deps] Installing dependencies from {req_file} to {libs_dir}...")
    try:
        cmd = [
            sys.executable, '-m', 'pip', 'install',
            '--target', libs_dir,
            '-r', req_file,
            '--quiet', '--no-warn-script-location'
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if res.returncode == 0:
            with open(hash_file, 'w', encoding='utf-8') as hf:
                hf.write(current_hash)
            print(f"[Plugin-Deps] Successfully installed dependencies for {os.path.basename(plugin_dir)}")
        else:
            print(f"[Plugin-Deps Error] pip install failed: {res.stderr}")
    except Exception as e:
        print(f"[Plugin-Deps Error] Failed to execute pip install for {plugin_dir}: {e}")

class MetadataFactory:
    _instance = None
    _cached_provider = None
    _loaded_provider_name = None
    _last_known_load_status = {}  # provider_name -> 'success'|'error' (프로세스 생애주기 동안의 마지막 기록 상태, DB 중복 기록 방지용)

    # 플러그인 discovery(디렉토리 스캔 + subprocess 사용 보안 스캔 + import) 결과 캐시.
    # 대시보드/카테고리 플러그인/위젯 등 여러 API가 요청마다 get_available_providers()를
    # 부르는데, 그때마다 설치된 모든 플러그인의 .py 소스를 통째로 다시 읽어 정규식 스캔하고
    # 재import하는 비용이 그대로 반복돼 플러그인이 늘어날수록 체감 지연이 커졌다. 이 서버는
    # gunicorn 1-worker/4-thread로 운영되므로(project_page_turn_experiment_pilot 메모 참고)
    # Redis 없이 프로세스 메모리 캐시만으로 충분히 공유된다.
    # TTL을 짧게(기본 30초) 둔 이유: 관리자가 SSH로 plugins/metadata/에 파일을 직접 넣거나
    # 지우는 경로(샘플 설치 UI를 거치지 않는 경우)는 아래 명시적 invalidate 훅이 못 잡으므로,
    # 최악의 경우에도 이 시간 안에는 스스로 새로고침되도록 하기 위함이다.
    _discovery_cache = None
    _discovery_cache_at = 0.0
    _discovery_ttl_seconds = 30.0
    _discovery_lock = threading.Lock()

    @classmethod
    def hot_reload_plugin(cls, plugin_id=None):
        """
        플러그인 파일 변경 직후 Python import 캐시와 provider 캐시를 초기화합니다.
        plugin_id가 주어지면 해당 패키지 하위 모듈만 언로드합니다.
        """
        importlib.invalidate_caches()
        cls.invalidate_discovery_cache()

        target = str(plugin_id or '').strip()
        removed_modules = []

        if target:
            base = f"plugins.metadata.{target}"
            prefixes = (base, f"{base}.")
            for name in list(sys.modules.keys()):
                if name in prefixes or any(name.startswith(prefix) for prefix in prefixes):
                    sys.modules.pop(name, None)
                    removed_modules.append(name)

            if cls._loaded_provider_name == target:
                cls._cached_provider = None
                cls._loaded_provider_name = None
            cls._last_known_load_status.pop(target, None)
        else:
            for name in list(sys.modules.keys()):
                if name.startswith('plugins.metadata.') and name != 'plugins.metadata.base':
                    sys.modules.pop(name, None)
                    removed_modules.append(name)

            cls._cached_provider = None
            cls._loaded_provider_name = None
            cls._last_known_load_status.clear()

        return {
            'plugin_id': target or None,
            'removed_modules': removed_modules,
            'removed_count': len(removed_modules),
            'provider_cache_cleared': (cls._loaded_provider_name is None),
        }

    @classmethod
    def _build_expected_class_names(cls, provider_name):
        names = []
        # Backward-compatible naming (e.g. naver_book -> Naver_bookMetadataProvider)
        names.append(f"{provider_name.capitalize()}MetadataProvider")
        # CamelCase naming (e.g. naver_book -> NaverBookMetadataProvider)
        camel = ''.join(part.capitalize() for part in provider_name.split('_') if part)
        if camel:
            names.append(f"{camel}MetadataProvider")
        return names

    @classmethod
    def _find_provider_class(cls, module, provider_name):
        target_class = None
        for expected_class_name in cls._build_expected_class_names(provider_name):
            if hasattr(module, expected_class_name):
                cls_candidate = getattr(module, expected_class_name)
                if isinstance(cls_candidate, type) and issubclass(cls_candidate, BaseMetadataProvider) and cls_candidate is not BaseMetadataProvider:
                    target_class = cls_candidate
                    break

        if target_class:
            return target_class

        for attr_name in dir(module):
            attr = getattr(module, attr_name)
            if isinstance(attr, type) and issubclass(attr, BaseMetadataProvider) and attr is not BaseMetadataProvider:
                return attr
        return None

    @classmethod
    def _import_provider_module_and_class(cls, provider_name):
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        plugin_dir = os.path.join(base_dir, 'plugins', 'metadata', provider_name)
        single_file = os.path.join(base_dir, 'plugins', 'metadata', f'{provider_name}.py')
        # 코어 자체(ffmpeg/rclone 호출 등)는 이 경로를 거치지 않으므로 영향 없음 - 여기서 검사하는
        # 대상은 어디까지나 plugins/metadata/<id> 아래 설치된 서드파티 플러그인 코드뿐이다.
        _scan_plugin_for_forbidden_subprocess_usage(plugin_dir, single_file, provider_name=provider_name)

        if os.path.isdir(plugin_dir):
            ensure_plugin_dependencies(plugin_dir)

        candidate_modules = [
            f"plugins.metadata.{provider_name}",
            f"plugins.metadata.{provider_name}.{provider_name}",
            f"plugins.metadata.{provider_name}.provider",
        ]

        last_error = None
        for module_path in candidate_modules:
            try:
                module = importlib.import_module(module_path)
                target_class = cls._find_provider_class(module, provider_name)
                if target_class:
                    return module, target_class
            except Exception as e:
                last_error = e

        if last_error:
            raise last_error
        raise ImportError(f"Provider '{provider_name}' module load failed.")

    @classmethod
    def _validate_safe_plugin_path(cls, plugin_dir, target_filename):
        """
        보안 검증: plugins/metadata/{plugin_id} 디렉토리 상위 탈출(../) 및 외부 심볼릭링크 접근 원천 차단
        """
        abs_plugin_dir = os.path.abspath(plugin_dir)
        target_path = os.path.abspath(os.path.join(abs_plugin_dir, target_filename))

        # Path Traversal (../) 및 절대경로 외부 탈출 검증
        if not target_path.startswith(abs_plugin_dir + os.sep) and target_path != abs_plugin_dir:
            raise SecurityError(f"[SecurityAlert] Path traversal attempt blocked: {target_filename}")

        # 심볼릭링크 외부 주입 차단
        if os.path.islink(target_path):
            real_path = os.path.realpath(target_path)
            if not real_path.startswith(abs_plugin_dir + os.sep):
                raise SecurityError(f"[SecurityAlert] Symlink traversal attempt blocked: {target_filename}")

        return target_path

    @classmethod
    def _load_plugin_ui_bundle(cls, provider_name, target='view'):
        """
        플러그인 UI 번들 서빙 (target='view' | 'settings' | 'detail' | 'dashboard')
        - target='view': index.html, style.css, script.js (카테고리 메인 뷰포트용)
        - target='settings': settings.html, settings.css, settings.js (환경설정 탭 커스텀 폼용)
        - target='detail': detail/index.html, detail/style.css, detail/script.js (도서 상세페이지
          본문 대체용 - category_tab의 view 번들과 파일명이 겹치지 않도록 detail/ 서브디렉토리 사용)
        - target='dashboard': dashboard.html, dashboard.css, dashboard.js (home_widget 커스텀
          CSS/이미지용, 선택 - 없으면 프론트가 기존 items 화이트리스트 렌더러로 폴백한다)
        """
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        plugin_dir = os.path.join(base_dir, 'plugins', 'metadata', provider_name)
        if not os.path.isdir(plugin_dir):
            return None

        bundle = {}
        if target == 'settings':
            file_map = {
                'html': 'settings.html',
                'css': 'settings.css',
                'js': 'settings.js',
            }
        elif target == 'detail':
            file_map = {
                'html': 'detail/index.html',
                'css': 'detail/style.css',
                'js': 'detail/script.js',
            }
        elif target == 'dashboard':
            file_map = {
                'html': 'dashboard.html',
                'css': 'dashboard.css',
                'js': 'dashboard.js',
            }
        else:
            file_map = {
                'html': 'index.html',
                'css': 'style.css',
                'js': 'script.js',
            }

        for key, file_name in file_map.items():
            try:
                safe_file_path = cls._validate_safe_plugin_path(plugin_dir, file_name)
                if os.path.isfile(safe_file_path):
                    with open(safe_file_path, 'r', encoding='utf-8') as f:
                        bundle[key] = f.read()
            except SecurityError as se:
                print(f"[MetadataFactory SecurityAlert] {se}")
            except Exception as e:
                print(f"[MetadataFactory] Plugin UI asset load failed ({provider_name}/{file_name}): {e}")

        return bundle if bundle else None

    @classmethod
    def _record_load_status(cls, provider_name, status, message=None):
        """
        플러그인 로드 시도 결과를 DB에 이력으로 남긴다. 매 discovery 호출마다(요청당 1회) 불리므로,
        직전에 기록한 상태와 동일하면(상태 변화 없음) DB 기록을 건너뛰어 쓰기 폭주를 막는다.
        이 기록 자체가 실패해도 플러그인 로딩 흐름에는 영향을 주지 않는다(항상 조용히 무시).
        """
        try:
            if cls._last_known_load_status.get(provider_name) == status:
                return
            cls._last_known_load_status[provider_name] = status
            from repositories.plugin_repository import PluginRepository
            PluginRepository.record_load_event('general', provider_name, status, (str(message)[:500] if message else None))
        except Exception as e:
            print(f"[MetadataFactory] Failed to record plugin load status ({provider_name}): {e}")

    @classmethod
    def _discover_provider_classes(cls, force_refresh=False):
        """설치된 플러그인 목록을 (provider_name, target_class) 튜플로 반환. 결과는 프로세스
        메모리에 TTL 캐시된다 - force_refresh=True는 관리자가 명시적으로 "새로고침"을 요청한
        경우(플러그인 로드 상태 패널)에만 사용해서 캐시를 건너뛰고 즉시 재스캔한다."""
        if not force_refresh and cls._discovery_cache is not None:
            if (time.monotonic() - cls._discovery_cache_at) < cls._discovery_ttl_seconds:
                return cls._discovery_cache

        with cls._discovery_lock:
            # 락 대기 중 다른 스레드가 이미 갱신했으면 재사용 (동시 요청 폭주 시 중복 스캔 방지)
            if not force_refresh and cls._discovery_cache is not None:
                if (time.monotonic() - cls._discovery_cache_at) < cls._discovery_ttl_seconds:
                    return cls._discovery_cache

            discovered = cls._discover_provider_classes_uncached()
            cls._discovery_cache = discovered
            cls._discovery_cache_at = time.monotonic()
            return discovered

    @classmethod
    def _discover_provider_classes_uncached(cls):
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        plugins_dir = os.path.join(base_dir, 'plugins', 'metadata')
        discovered = []

        if not os.path.exists(plugins_dir):
            return discovered

        candidate_provider_names = []
        for entry in os.listdir(plugins_dir):
            full_path = os.path.join(plugins_dir, entry)
            if entry in ('__pycache__',) or entry.startswith('__'):
                continue
            if entry == 'base.py':
                continue
            if os.path.isfile(full_path) and entry.endswith('.py'):
                candidate_provider_names.append(entry[:-3])
            elif os.path.isdir(full_path):
                candidate_provider_names.append(entry)

        try:
            from repositories.plugin_repository import PluginRepository
            PluginRepository.prune_stale_load_events('general', candidate_provider_names)
        except Exception as e:
            print(f"[MetadataFactory] Failed to prune stale plugin load events: {e}")

        for provider_name in candidate_provider_names:
            try:
                _, target_class = cls._import_provider_module_and_class(provider_name)
                if target_class:
                    discovered.append((provider_name, target_class))
                    cls._record_load_status(provider_name, 'success')
            except Exception as e:
                print(f"[MetadataFactory] Plugin load failed ({provider_name}): {e}")
                traceback.print_exc()
                cls._record_load_status(provider_name, 'error', e)

        return discovered

    @classmethod
    def invalidate_discovery_cache(cls):
        """plugins/metadata/ 아래 파일이 바뀐 뒤(설치/업데이트/삭제) 다음 조회부터 즉시
        반영되도록 discovery 캐시를 비운다. hot_reload_plugin()이 이미 이 시점들을 알고
        있으므로 거기서 함께 호출된다 - 별도 호출부를 추가로 늘릴 필요 없음."""
        cls._discovery_cache = None

    @classmethod
    def get_provider(cls) -> BaseMetadataProvider:
        """
        .env 설정에 지정된 METADATA_PROVIDER를 읽어와 동적으로 플러그인을 로드 및 인스턴스화하여 반환합니다.
        싱글톤 패턴으로 구현하여 매 호출마다 임포트가 새로 일어나지 않도록 합니다.
        """
        # 1. 설정값 읽기 (기본 공급자는 없다 - .env METADATA_PROVIDER를 지정한 경우만)
        provider_name = cls._get_provider_name_from_env()
        if not provider_name:
            raise ValueError("기본 메타데이터 플러그인이 지정되지 않았습니다(.env METADATA_PROVIDER). 검색할 플러그인을 직접 고르세요.")

        # 2. 캐시된 Provider가 있고, Provider 설정이 바뀌지 않았다면 캐시 반환
        if cls._cached_provider and cls._loaded_provider_name == provider_name:
            return cls._cached_provider

        print(f"[MetadataFactory] Attempting to load metadata provider: '{provider_name}'")
        
        try:
            module, target_class = cls._import_provider_module_and_class(provider_name)

            if not target_class:
                raise ImportError(f"Provider '{provider_name}'에서 BaseMetadataProvider 구현 클래스를 찾을 수 없습니다.")

            # 5. 인스턴스 생성 및 캐시
            cls._cached_provider = target_class()
            cls._loaded_provider_name = provider_name
            print(f"[MetadataFactory] Provider loaded: {target_class.__name__}")
            return cls._cached_provider

        except Exception as e:
            # 다른 플러그인으로 조용히 넘어가지 않는다 - 엉뚱한 출처의 메타데이터가 적용되는 것을 막는다
            # (예전엔 알라딘으로 폴백했다. 알라딘 Open API 지원 종료로 2.9.6에서 제거)
            print(f"[MetadataFactory ERROR] Provider '{provider_name}' load failed: {e}")
            raise ValueError(f"'{provider_name}' 메타데이터 플러그인을 불러오지 못했습니다: {e}") from e

    @classmethod
    def _get_provider_name_from_env(cls) -> str:
        """.env 설정 파일에서 METADATA_PROVIDER 값을 읽어옵니다. 없으면 None(기본 공급자 없음 - 검색할 플러그인을 직접 고른다)."""
        provider_name = None
        try:
            base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            env_path = os.path.join(base_dir, '.env')
            if os.path.exists(env_path):
                with open(env_path, 'r', encoding='utf-8') as f:
                    for line in f:
                        if line.strip().startswith('METADATA_PROVIDER='):
                            val = line.split('=', 1)[1].strip()
                            if val:
                                provider_name = val
                                break
        except Exception as e:
            print(f"[MetadataFactory] Failed to read .env, using default: {e}")
        return provider_name.lower() if provider_name else None

    @classmethod
    def get_all_searchable_providers(cls):
        """
        plugins/metadata 디렉토리의 모든 파이썬 파일들을 조회하여
        BaseMetadataProvider를 상속받고 is_searchable=True인 플러그인 목록을 
        각 플러그인의 활성화 여부, 설정 명세, 현재 설정값과 함께 반환합니다.
        """
        providers = []
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        plugins_dir = os.path.join(base_dir, 'plugins', 'metadata')
        
        if not os.path.exists(plugins_dir):
            return providers

        db_settings = {}
        try:
            # pyrefly: ignore [missing-import]
            from repositories.metadata_repository import MetadataRepository 
            db_settings = MetadataRepository.get_all_settings('general')
        except Exception as e:
            print(f"[MetadataFactory] Failed to preload DB settings: {e}")

        seen_ids = set()
        for provider_name, target_class in cls._discover_provider_classes():
            try:
                if not target_class:
                    continue

                p_id = getattr(target_class, 'id', provider_name)
                if p_id in seen_ids:
                    continue
                seen_ids.add(p_id)

                p_name = getattr(target_class, 'name', provider_name)
                p_searchable = getattr(target_class, 'is_searchable', True)
                p_schema = getattr(target_class, 'config_schema', [])

                if p_searchable:
                    # DB로부터 활성화 상태 획득 (디폴트는 True '1')
                    enabled_key = f"PLUGIN_ENABLED_{p_id}"
                    is_enabled = db_settings.get(enabled_key, '1') == '1'

                    # DB로부터 설정 데이터 획득 (디폴트는 {})
                    config_key = f"PLUGIN_CONFIG_{p_id}"
                    config_val = db_settings.get(config_key, '{}')
                    config_data = {}
                    try:
                        config_data = json.loads(config_val)
                    except Exception:
                        pass

                    provider_item = {
                        'id': p_id,
                        'name': p_name,
                        'enabled': is_enabled,
                        'config_schema': p_schema,
                        'config': config_data
                    }

                    ui_bundle = cls._load_plugin_ui_bundle(p_id)
                    if ui_bundle:
                        provider_item['ui'] = ui_bundle

                    providers.append(provider_item)
            except Exception as e:
                print(f"[MetadataFactory] Plugin load failed ({provider_name}): {e}")
        return providers

    @classmethod
    def get_available_providers(cls, include_view_ui=True, include_settings_ui=True, include_detail_ui=False):
        """Return all discovered providers (including non-searchable) with enabled/config state.

        include_view_ui/include_settings_ui: 대부분의 호출부(사이드바 카테고리 탭, 대시보드
        위젯 목록, 권한 매트릭스 등)는 category_tab/home_widget 같은 가벼운 메타데이터만
        필요한데도, 예전엔 여기서 플러그인마다 무조건 UI 번들 파일(index.html/style.css/
        script.js, settings.*)을 디스크에서 읽어 응답에 실어 날랐다 - 사이드바 부문 전환마다
        느껴지던 지연의 실제 원인. 번들 파일 자체가 필요한 소수 호출부만 명시적으로 True를
        넘기도록 하고, 기본값은 기존 동작과 동일하게 유지한다."""
        providers = []

        import database
        import json

        db_settings = {}
        try:
            from repositories.metadata_repository import MetadataRepository
            db_settings = MetadataRepository.get_all_settings('general')
        except Exception as e:
            print(f"[MetadataFactory] Failed to preload DB settings: {e}")

        seen_ids = set()
        for provider_name, target_class in cls._discover_provider_classes():
            try:
                p_id = getattr(target_class, 'id', provider_name)
                if p_id in seen_ids:
                    continue
                seen_ids.add(p_id)

                p_name = getattr(target_class, 'name', provider_name)
                p_searchable = getattr(target_class, 'is_searchable', True)
                p_schema = getattr(target_class, 'config_schema', [])
                p_widget = getattr(target_class, 'dashboard_widget', None)
                p_home_widget = getattr(target_class, 'home_widget', None)
                p_category_tab = getattr(target_class, 'category_tab', None)
                p_detail_sidebar_widget = getattr(target_class, 'detail_sidebar_widget', None)
                p_smart_recommend_widget = getattr(target_class, 'smart_recommend_widget', None)
                p_detail_view = getattr(target_class, 'detail_view', None)
                p_rating_widget = getattr(target_class, 'rating_widget', None)
                p_update_manifest = getattr(target_class, 'update_manifest', None)
                p_admin_only = getattr(target_class, 'admin_only', False)

                enabled_key = f"PLUGIN_ENABLED_{p_id}"
                is_enabled = db_settings.get(enabled_key, '1') == '1'

                config_key = f"PLUGIN_CONFIG_{p_id}"
                config_val = db_settings.get(config_key, '{}')
                config_data = {}
                try:
                    config_data = json.loads(config_val)
                except Exception:
                    pass

                provider_item = {
                    'id': p_id,
                    'name': p_name,
                    'enabled': is_enabled,
                    'is_searchable': p_searchable,
                    'config_schema': p_schema,
                    'config': config_data,
                    'dashboard_widget': p_widget,
                    'home_widget': p_home_widget,
                    'category_tab': p_category_tab,
                    'detail_sidebar_widget': p_detail_sidebar_widget,
                    'smart_recommend_widget': p_smart_recommend_widget,
                    'detail_view': p_detail_view,
                    'rating_widget': p_rating_widget,
                    'update_manifest': p_update_manifest,
                    'admin_only': bool(p_admin_only),
                }

                if include_settings_ui:
                    settings_ui = cls._load_plugin_ui_bundle(p_id, target='settings')
                    if settings_ui:
                        provider_item['settings_ui'] = settings_ui

                if include_view_ui:
                    view_ui = cls._load_plugin_ui_bundle(p_id, target='view')
                    if view_ui:
                        provider_item['ui'] = view_ui

                if include_detail_ui and p_detail_view:
                    detail_ui = cls._load_plugin_ui_bundle(p_id, target='detail')
                    if detail_ui:
                        provider_item['detail_ui'] = detail_ui

                providers.append(provider_item)
            except Exception as e:
                print(f"[MetadataFactory] Plugin load failed ({provider_name}): {e}")

        return providers

    @classmethod
    def get_provider_by_id(cls, provider_id) -> BaseMetadataProvider:
        """
        특정 provider_id (예: 'naver_book')에 부합하는 메타데이터 Provider 인스턴스를 동적으로 로드하여 반환합니다.
        단, 해당 플러그인이 비활성화(PLUGIN_ENABLED_{provider_id} == '0')된 경우 예외를 발생시킵니다.
        """
        if not provider_id:
            provider_id = cls._get_provider_name_from_env()
        if not provider_id:
            raise ValueError("검색에 쓸 메타데이터 플러그인을 선택하세요. (설치된 검색용 플러그인이 없으면 먼저 설치해 주세요)")

        is_enabled = True
        try:
            from repositories.metadata_repository import MetadataRepository
            val = MetadataRepository.get_setting_value('general', f"PLUGIN_ENABLED_{provider_id}")
            if val == '0':
                is_enabled = False
        except Exception:
            pass
            
        if not is_enabled:
            print(f"[MetadataFactory] Warning: Requested plugin '{provider_id}'is disabled.")
            raise ValueError(f"'{provider_id}' 플러그인이 비활성화 상태입니다. 환경설정에서 먼저 활성화해 주세요.")
            
        try:
            _, target_class = cls._import_provider_module_and_class(provider_id)
        except Exception as e:
            print(f"[MetadataFactory] provider_id '{provider_id}' load failed: {e}")
            raise ValueError(f"'{provider_id}' 메타데이터 플러그인을 찾을 수 없습니다.") from e
        if not target_class:
            raise ValueError(f"'{provider_id}' 플러그인에 메타데이터 검색 기능이 없습니다.")
        # 요청한 플러그인을 못 쓰면 다른 플러그인(예전엔 기본 공급자)으로 넘어가지 않는다 - 엉뚱한 출처의 메타 적용 방지(2.9.6)
        return target_class()

    @classmethod
    def start_all_plugin_background_services(cls):
        """앱 부팅 시 1회 호출. start_background_service()를 오버라이드한
        활성화 플러그인에 한해 호출해 상시 백그라운드 서비스(예: 파일시스템 워처)를
        기동시킨다. 플러그인 하나의 실패가 앱 부팅을 막지 않도록 개별적으로 감싼다."""
        try:
            providers = cls.get_available_providers(include_view_ui=False, include_settings_ui=False)
        except Exception as e:
            print(f"[MetadataFactory] start_all_plugin_background_services: provider list load failed: {e}")
            return

        # 꺼졌거나 폴더가 지워진 플러그인이 남긴 문제 카드 정리 (플러그인 문제 카드 계약)
        try:
            from services.plugin_problem_service import cleanup_inactive_plugins
            cleanup_inactive_plugins([p.get('id') for p in providers if p.get('enabled')])
        except Exception as e:
            print(f"[MetadataFactory] plugin problem cleanup failed: {e}")

        for provider_item in providers:
            if not provider_item.get('enabled'):
                continue
            p_id = provider_item.get('id')
            try:
                _, target_class = cls._import_provider_module_and_class(p_id)
                if not target_class:
                    continue
                if target_class.start_background_service is BaseMetadataProvider.start_background_service:
                    continue
                instance = target_class()
                instance.start_background_service('general')
                print(f"[MetadataFactory] Background service started for plugin '{p_id}'")
            except Exception as e:
                print(f"[MetadataFactory] Background service start failed for plugin '{p_id}': {e}")
