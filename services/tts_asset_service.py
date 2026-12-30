# -*- coding: utf-8 -*-
"""
tts_asset_service.py - 브라우저 TTS(Supertonic 3, onnxruntime-web)가 쓰는 정적 자산 서빙 도우미.

합성은 전부 클라이언트(WebGPU/WASM)에서 한다. 서버는
  - ORT 런타임 파일(static/lib/onnxruntime-web)을 교차 출처 격리 헤더와 함께 내주고,
  - HF 직접 다운로드가 막힌 브라우저를 위해 모델 가중치를 한 번 받아 캐시해 둔다.
"""
import hashlib
import os
import threading

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 멀티스레드 WASM(SharedArrayBuffer)에 COOP/COEP가 필요한데, 다른 화면에 영향을 주지 않도록
# TTS 페이지와 ORT 런타임 파일 응답에만 붙인다.
ORT_DIR = os.path.join(_ROOT, 'static', 'lib', 'onnxruntime-web')
ORT_FILES = {
    'ort.all.min.mjs',
    'ort-wasm-simd-threaded.jsep.mjs',
    'ort-wasm-simd-threaded.jsep.wasm',
}

# 모델 가중치 대체 경로. 기본은 브라우저가 HF에서 직접 받지만, HF가 가중치를 다른 도메인의
# CDN(us.aws.cdn.hf.co 등)으로 리다이렉트하면서 CDN 엣지가 Origin을 그대로 되돌려 주는 경우
# 브라우저가 리다이렉트 뒤 Origin을 null로 바꾸는 규칙과 어긋나 CORS로 막힌다. 그때만
# tts_core.js의 resumableFetch가 이 경로로 넘어온다. 서버는 파일마다 한 번만 받아 캐시한다.
# 리비전은 static/js/tts/tts_core.js의 MODEL_REVISION과 같아야 한다.
MODEL_REPO = 'Supertone/supertonic-3'
MODEL_REVISION = '724fb5abbf5502583fb520898d45929e62f02c0b'
MODEL_FILES = {
    'duration_predictor.onnx',
    'text_encoder.onnx',
    'vector_estimator.onnx',
    'vocoder.onnx',
}
MODEL_DIR = os.path.join(_ROOT, 'cache', 'tts_models', MODEL_REVISION)

_locks = {}
_locks_guard = threading.Lock()


def cross_origin_isolate(response):
    response.headers['Cross-Origin-Opener-Policy'] = 'same-origin'
    response.headers['Cross-Origin-Embedder-Policy'] = 'require-corp'
    return response


def ensure_model(name):
    """name(onnx 가중치) 파일이 캐시에 없으면 HF에서 받아 저장하고 경로를 돌려준다."""
    return _ensure(f'onnx/{name}', os.path.join(MODEL_DIR, name))


# 서버 미리 만들기(services/tts_engine.py)가 추가로 쓰는 파일. 브라우저는 HF에서 직접 받는다.
ENGINE_CONFIG_FILES = ('tts.json', 'unicode_indexer.json')


def ensure_engine_file(rel_path):
    """onnx/tts.json, onnx/unicode_indexer.json, voice_styles/F1.json 같은 엔진 보조 파일.
    onnx/ 아래 파일은 가중치와 같은 자리(MODEL_DIR)에, voice_styles/는 하위 폴더에 둔다."""
    if rel_path.startswith('onnx/'):
        local = os.path.join(MODEL_DIR, rel_path[len('onnx/'):])
    else:
        local = os.path.join(MODEL_DIR, *rel_path.split('/'))
    return _ensure(rel_path, local)


def _ensure(rel_path, path, url=None, headers=None, expected_sha256=None):
    """rel_path 파일이 캐시에 없으면 HF에서 받아 sha256(X-Linked-ETag, LFS 파일만 있음)을 확인한 뒤 저장한다.
    같은 파일을 동시에 요청하면 한 스레드만 받고 나머지는 기다린다. 워커가 여럿이어도 임시 파일명이
    달라서 섞이지 않고, os.replace가 원자적이라 반쯤 받은 파일이 노출되지 않는다.
    url/headers를 주면 그 주소에서 받는다(Phonon: 미러 또는 토큰을 붙인 공식 저장소).
    expected_sha256을 주면 그 값과 비교한다(미러는 X-Linked-ETag가 없어 코드에 고정한 값으로 확인)."""
    if os.path.isfile(path):
        return path
    with _locks_guard:
        lock = _locks.setdefault(path, threading.Lock())
    with lock:
        if os.path.isfile(path):
            return path
        import requests
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if url is None:
            url = f'https://huggingface.co/{MODEL_REPO}/resolve/{MODEL_REVISION}/{rel_path}'
        tmp = f'{path}.{os.getpid()}.{threading.get_ident()}.part'
        try:
            # requests는 다른 호스트(HF → CDN)로 리다이렉트될 때 Authorization을 떼므로 토큰이 CDN으로 가지 않는다
            with requests.get(url, stream=True, timeout=(10, 60), headers=headers or {}) as r:
                r.raise_for_status()
                first = r.history[0] if r.history else r
                expected = (first.headers.get('X-Linked-ETag') or '').strip('"').lower()
                digest = hashlib.sha256()
                with open(tmp, 'wb') as f:
                    for chunk in r.iter_content(chunk_size=1 << 20):
                        f.write(chunk)
                        digest.update(chunk)
            # X-Linked-ETag는 LFS 파일에만 있는 sha256(64자리)이다. 작은 json 파일은 git 해시라 비교하지 않는다
            if expected_sha256 is not None:
                # 고정한 값이 있으면 반드시 맞아야 한다 (값이 비정상이어도 받지 않는다 — 확인 없이 통과시키지 않음)
                if digest.hexdigest() != expected_sha256:
                    raise ValueError(f'{rel_path}: sha256 mismatch')
            elif len(expected) == 64 and digest.hexdigest() != expected:
                raise ValueError(f'{rel_path}: sha256 mismatch')
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    return path


# ---- Phonon (Gradium) 한국어 엔진 ----
# 관리자 설정 TTS_ENGINE이 'phonon'(기본)이면 듣기 화면이 Phonon 40M 한국어로 합성하고, 'supertonic'이면 Supertonic 3.
# 모델(gradium/phonon-40m-ko)은 CC BY-NC 4.0이고 HF에서 gated라, 토큰 없이 받도록 공개 저장소 BookOasis_stable의
# 릴리스에 원본 그대로 미러해 두었다(저작자 표시·라이선스 링크·"변경 없음"을 릴리스에 적음, 비상업 재배포 허용 범위).
# 서버가 미러에서 받아 sha256을 확인하고 같은 출처로 내준다. 관리자가 환경 변수 TTS_PHONON_HF_TOKEN을 두면
# 미러 대신 HF 공식 저장소에서 받는다(미러가 막혔을 때). 가중치는 git 저장소에 넣지 않는다.
# 런타임(static/lib/phonon-tts, npm phonon-tts 0.8.5)은 MIT OR Apache-2.0이라 같이 배포한다.
ENGINE_SETTING = 'TTS_ENGINE'
ENGINES = ('phonon', 'supertonic')
DEFAULT_ENGINE = 'phonon'
PHONON_TOKEN_ENV = 'TTS_PHONON_HF_TOKEN'
PHONON_REPO = 'gradium/phonon-40m-ko'
# 리비전은 static/js/tts/tts_core.js의 PHONON_REVISION과 같아야 한다 (URL에 들어가 브라우저 캐시 키가 된다)
PHONON_REVISION = '465cbb073b089036a411a2b4884be569ef59cc3d'
PHONON_MIRROR_TAG = 'phonon-40m-ko-465cbb0'
PHONON_MIRROR_BASE = f'https://github.com/leeyj/BookOasis_stable/releases/download/{PHONON_MIRROR_TAG}'
# 위 리비전의 파일 sha256 (미러와 공식 저장소 모두 이 값으로 확인한다)
PHONON_FILE_SHA256 = {
    'config.json': '1828163e7db99f6f3ad287aa3c56296e6abcfe521a1031cd4bf974505c19163e',
    'tokenizer.json': 'd3fe07052b5b7c798011e086a3e39a964689782adef4198aad783e30ef383ac8',  # gitleaks:allow (public checksum)
    'model.q8.gguf': 'd873673cb6e17503d4f64e4ce42454075b8ff661954233c397894f0e976d6151',
}
PHONON_FILES = frozenset(PHONON_FILE_SHA256)
PHONON_DIR = os.path.join(_ROOT, 'cache', 'tts_models', 'phonon-40m-ko', PHONON_REVISION)
# 목소리는 공개 저장소(Apache 2.0)에 있다. 이름 → 파일 (gradium/phonon-voices voices.jsonl의 한국어 6개)
PHONON_VOICES_REPO = 'gradium/phonon-voices'
PHONON_VOICES_REVISION = 'bedb08b99d9e5470eb17fc0005b0049c7e54f748'
PHONON_VOICE_FILES = {
    'Yerin': 'm53CDWnTOObw46D8.safetensors',
    'Mijin': 'H0WjBRkRqKpzxPh5.safetensors',
    'Hyesun': 'HCTEsoihszkrGi2w.safetensors',
    'Hyunwoo': '6IV9sp4Tw1mEQxLL.safetensors',
    'Jinwoo': 'aQtjZAz2UFAnBlsT.safetensors',
    'Kyungmin': 'QXVwBfAKlTCQJyrp.safetensors',
}
PHONON_LIB_DIR = os.path.join(_ROOT, 'static', 'lib', 'phonon-tts')
PHONON_LIB_VERSION = '0.8.5'


def engine():
    """듣기 엔진 — 관리자 설정 TTS_ENGINE ('phonon' 기본 | 'supertonic')"""
    from services.settings_service import SettingsService
    value = str(SettingsService.get(ENGINE_SETTING, DEFAULT_ENGINE) or '').strip().lower()
    return value if value in ENGINES else DEFAULT_ENGINE


def phonon_enabled():
    return engine() == 'phonon'


def phonon_token():
    return (os.environ.get(PHONON_TOKEN_ENV) or '').strip()


def ensure_phonon_file(name):
    """모델 파일(config/tokenizer/가중치)을 미러(토큰이 있으면 HF 공식)에서 받아 sha256을 확인하고 캐시한다."""
    if name not in PHONON_FILES:
        raise ValueError(f'unknown phonon file: {name}')
    token = phonon_token()
    if token:
        url = f'https://huggingface.co/{PHONON_REPO}/resolve/{PHONON_REVISION}/{name}'
        headers = {'Authorization': f'Bearer {token}'}
    else:
        url, headers = f'{PHONON_MIRROR_BASE}/{name}', None
    return _ensure(f'phonon/{name}', os.path.join(PHONON_DIR, name), url=url, headers=headers,
                   expected_sha256=PHONON_FILE_SHA256[name])


def ensure_phonon_voice(voice):
    """공개 목소리 파일. 브라우저가 HF CDN에서 CORS로 막히는 일이 있어(Supertonic 때 실측) 같이 서버가 내준다."""
    file_name = PHONON_VOICE_FILES.get(voice)
    if not file_name:
        raise ValueError(f'unknown phonon voice: {voice}')
    url = f'https://huggingface.co/{PHONON_VOICES_REPO}/resolve/{PHONON_VOICES_REVISION}/voices/{file_name}'
    return _ensure(f'phonon/voices/{file_name}', os.path.join(PHONON_DIR, 'voices', f'{voice}.safetensors'), url=url)
