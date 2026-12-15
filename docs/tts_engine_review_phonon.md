# TTS 엔진 검토: Supertonic 3 → Gradium Phonon (2026-12-14, 진행 중)

## 왜 검토하나
듣기(TTS)의 한국어 낭독 음질과 자연스러움을 높이려고 검토한다. 크기와 속도는 부수 이점으로만 본다.

## 확인한 사실
근거는 실측이다. npm `phonon-tts` 0.8.5 tarball, 데모 페이지의 `models.json`, HF API(`gradium/phonon-40m-ko`), 상위 저장소 README에서 확인했다.

| 항목 | Phonon | 현재 Supertonic 3 |
|---|---|---|
| 한국어 | `gradium/phonon-40m-ko` 한 가지(31m은 영어 전용). 음성 6개: Yerin, Mijin, Hyesun(여), Hyunwoo, Jinwoo, Kyungmin(남) | 지원 |
| 가중치 라이선스 | **CC BY-NC 4.0**(31m만 Apache 2.0) | OpenRAIL |
| 받기 | 40m은 gated다(약관 동의 후 자동 승인). 브라우저 패키지는 토큰을 보낼 수 없으므로 서버가 받아서 내줘야 한다 | HF에서 직접 받음 |
| 크기 | 약 75MB (q8 GGUF) | 약 398MB |
| 런타임 | Rust→WASM 워커(SIMD), 스레드는 COOP/COEP가 있어야 함, WebGPU는 선택. 코드 MIT/Apache | onnxruntime-web |
| 출력 | 24kHz mono, 80ms 단위 스트리밍 | 조각 단위 |
| 서버 | PyPI `ptts`(CPython 3.9+ 휠). 40m은 HF_TOKEN이 필요 | onnxruntime CPU |
| 성숙도 | 40m-ko 마지막 수정 2026-12-09, npm 관리자 1명 | 2026-09부터 운영 |

## 판정(잠정)
기술적으로는 교체할 수 있다. 다만 기본 엔진을 바꾸는 것은 권하지 않는다.
- 한국어 가중치가 비상업 라이선스다. 기본 엔진이 되면 상업 포크와 도입이 막힌다.
- gated라 관리자마다 HF 계정, 약관 동의, 토큰 설정을 해야 한다. 지금은 설정 없이 바로 된다.

청취 비교에서 Phonon이 분명히 나을 때만 **선택형 두 번째 엔진**(`TTS_ENGINE`, 기본값 supertonic)으로 넣는다. 비슷하면 폐기하고 그 결정을 여기에 적는다.

## 0단계: 청취 비교 방법
1. https://gradium-phonon.static.hf.space 에서 HF로 로그인한다. "Phonon 40M"을 고르고 Language를 Korean으로 둔다.
2. 아래 단락을 붙여 넣고 낭독에 맞는 음성 2개를 고른다(후보: Hyesun, Hyunwoo).
3. 같은 단락을 BookOasis `/listen`(Supertonic F1)으로도 듣는다. 화면에 나오는 TTFB와 xRTF도 적는다.

비교 단락(이 문서를 위해 새로 쓴 글):

- 대화문: 「정말 그렇게 생각해?」 수진이 물었다. 「응. 아니, 잘 모르겠어.」 민호는 한참을 망설이다가 고개를 저었다. 「내일 다시 얘기하자.」
- 숫자·날짜·단위: 2024년 3월 15일 오후 2시 30분, 기온은 영하 3.5도였다. 그는 1,250원을 내고 버스에 올라 12.7km를 달렸다.
- 영어 혼용: 그녀는 노트북을 열고 Python 스크립트를 실행했다. 화면에는 "Hello, world"라는 문장이 떴다.
- 긴 서술문: 조선 후기의 실학자들은 경세치용과 이용후생을 내세우며, 관념적인 성리학에서 벗어나 백성의 삶을 실제로 바꿀 수 있는 학문을 세우고자 하였으나, 그 뜻이 조정의 정책으로 이어지기까지는 오랜 시간이 걸렸다.
- 감탄·의성어: 아이고, 이게 무슨 일이야! 쾅 하는 소리와 함께 문이 열리자, 강아지가 멍멍 짖으며 뛰어나왔다.

판정 칸(사용자 기록):

| 단락 | Supertonic F1 | Phonon (음성: ) | 나은 쪽 |
|---|---|---|---|
| 대화문 | | | |
| 숫자·날짜 | | | |
| 영어 혼용 | | | |
| 긴 서술문 | | | |
| 감탄·의성어 | | | |

## 0단계 결과 (2026-12-14, 사용자 청취, 데모 페이지 Phonon 40M ko)
- 음질: 지금 Supertonic보다 **훨씬 낫다**(사용자 판정). 들은 대목은 무협, 로맨스, 고전, 일반 벤치에서 고른 것이고, 결과 wav는 로컬 `test/phonon/`에 있다(커밋하지 않음).
- 생성 속도(데모 화면의 xRTF): WebGPU 약 66배, CPU 약 6배 실시간.
- 단점: 괄호를 그대로 읽는다.
  - 데모 페이지에는 우리 전처리가 없다. `tts_core.js`의 `speakableText`는 한자 병기 `(流轉)`를 합성 전에 이미 빼고, 남은 한자는 한글 음으로 바꾼다. 따라서 병기 한자 문제는 우리 쪽 파이프라인에서는 생기지 않을 것으로 본다 [추정, Phonon으로 확인 안 됨].
  - 로맨스의 속마음 괄호 `(아, 아뿔싸…!)`처럼 한자가 아닌 괄호는 지금 엔진에도 그대로 넘어간다. Phonon용으로 괄호 기호만 빼는 규칙이 필요할 수 있다.
  - Phonon wasm에는 "괄호"를 소리 내어 읽게 하는 정규화 문자열이 없다(실측: grep 결과 0건).
- 결론: 청취 기준을 통과했다. 1단계 엔진 추상화로 넘어간다. 남은 결정은 라이선스 때문에 기본 엔진으로 할지, 선택형으로 할지다.

## 1단계 구현 (2026-12-14, 3.2.9, 커밋 전)
- (12/14 변경) 엔진은 관리자 설정 `TTS_ENGINE`이다. 기본값은 `phonon`이고 `supertonic`도 고를 수 있다. 불러오기에 실패하면 Supertonic 3을 쓴다.
- (12/14 변경) 모델은 공개 저장소 BookOasis_stable의 릴리스 `phonon-40m-ko-465cbb0`에 원본 그대로 미러해 두고, 서버가 고정한 sha256으로 확인한다. 토큰은 필요 없다. `TTS_PHONON_HF_TOKEN`을 두면 미러 대신 HF 공식 저장소에서 받는다.
  - 사용자 결정 근거: 일반 사용자는 HF 토큰을 받기 어렵다.
  - BookOasis 저장소는 비공개라 그 릴리스는 쓸 수 없다(실측: gh repo view).
  - 태그가 `v*`가 아니라 Docker 빌드가 돌지 않고, Latest로 표시하지 않는다.
- 서버: `services/tts_asset_service.py`가 gated 파일을 토큰으로 받아 `cache/tts_models/phonon-40m-ko/<rev>/`에 둔다. 라우트는 `/tts/phonon/model|voice|lib/...`이고, 런타임은 COEP 헤더를 붙여 내준다.
- 클라이언트: `tts_core.js`에 `phononModelSpec`과 `phononText`(괄호 기호 제거)를 두고, `tts_player.js`에 엔진 분기를 넣었다.
  - 속도는 `<audio>` 재생 속도로 맞춘다. Phonon은 속도 조건을 모델을 불러올 때만 받기 때문이다.
  - iOS는 CPU로 합성한다.
- 서버 미리 만들기는 Phonon을 쓰는 동안 꺼진다(`is_enabled`, 공개 설정). 2단계에서 `ptts`로 서버 합성을 붙인다.
- 실측(로컬 Chromium, 격리된 페이지, 우리 라우트와 서버 캐시로 내준 40m-ko, 목소리 Hyesun, 10.8초 분량):
  - CPU 3스레드: 실시간의 7.3배. WebGPU: 92배.
  - `phononText(speakableText())` 결과: 한자 병기 `(善香步)`가 빠지고, `(아, 아뿔싸…!)`는 괄호 기호만 빠진다.
  - 31m 영어 공개 모델은 CPU 4.5배, WebGPU 29배였다.
- 홈 서버 실측(2026-12-14, 사용자, 데스크톱 브라우저): WebGPU 약 99배, WASM 약 77배 실시간. 모바일 결과는 아래 "모바일 확인" 절.
- 미러 파일 확인:
  - config·tokenizer는 HF git blob 해시와 바이트 단위로 같다. 브라우저로 받으면서 CRLF로 바뀐 것을 원래대로 되돌렸다.
  - 가중치는 크기(74,553,568바이트)와 GGUF 헤더만 확인했다. HF API는 로그인하지 않은 요청에 gated 저장소의 sha256을 `*`로 가려 준다(실측). 그래서 HF 원본과의 해시 대조는 확인 안 됨이다.
  - 받은 사람: 사용자가 로그인한 브라우저로 HF에서 HTTPS로 받았다.

## 가중치를 미리 받아 넣기(재배포) 조사 (2026-12-14)
- 라이선스: CC BY-NC 4.0은 비상업 재배포를 허용한다. 조건은 저작자 표시, 라이선스 링크, 변경 여부 표시다.
- 상위 README FAQ 원문: "When you redistribute, keep the license and notices. For CC BY-NC 4.0, also credit Gradium, link to the license and say what you changed."
- 브라우저 안내 원문: "download its files and serve them with your app, under the model's license."
- gated 조건: HF 사용자 정보(username, email) 공유에 동의하는 것뿐이다. 별도 약관(`extra_gated_prompt`)은 없다(실측: HF API cardData).
- 판단:
  - 저장소에 직접 넣는 것은 권하지 않는다.
    - 75MB 바이너리가 git 이력에 영구히 남는다.
    - AGPL 코어를 포크해 상업적으로 쓰는 사람이 NC 가중치를 모르고 함께 배포하게 될 수 있다.
    - gated로 사용자 정보를 받으려는 Gradium의 의도를 우회한다. 라이선스 위반은 아니다(결정 대기).
  - 권하는 대안은 별도 위치(예: 사용자 소유 HF 저장소나 GitHub Release)에 표시 조건을 지켜 미러를 두고, 토큰 없이 받게 하는 것이다.

## 0단계: 서버 속도(대기)
.21에서 별도 venv에 `pip install ptts`를 설치해 40m-ko의 실시간 배율을 잰다. 비교 기준은 지금 CPU 약 10배 실시간이다. HF 토큰이 필요하다. 토큰은 저장소와 로그에 남기지 않는다.

## 통과하면 할 일(요약)
- 엔진 경계: `static/js/tts/tts_core.js`(MODEL_REVISION, pieceKey), `static/lib/supertonic/st_helper.js`, `services/tts_asset_service.py`, `services/tts_engine.py`, `services/supertonic_helper.py`.
- pieceKey에 엔진 id를 넣어 캐시와 `.pack`이 엔진끼리 섞이지 않게 한다. 가중치는 서버의 같은 출처 캐시로 내준다(번들하지 않음). 라이선스 표기(CC BY-NC, Gradium)를 넣는다. 토큰이 없거나 받기에 실패하면 Supertonic으로 되돌아간다.
- 위험 요소: iOS 잠금 화면 재생, 가중치 리비전 고정.

## 모바일 확인 (2026-12-14, 사용자)
- Android(Adreno 7xx, HTTPS, 교차 출처 격리 됨): WebGPU는 Dawn/Vulkan에서 셰이더 파이프라인(`codec-gemm`) 생성에 실패했다(VK_ERROR_UNKNOWN). 라이브러리가 CPU(WASM 3스레드)로 넘어가 재생은 정상이었다: 생성 4.2배, 끊김 0, 화면을 끈 채로도 생성이 이어짐.
- 보완: 같은 런타임 버전에서 WebGPU 실패를 localStorage(`bo-tts-phonon-gpu-failed`)에 기억해 두고, 다음 로드부터 자동일 때 바로 CPU로 연다. 백엔드를 WebGPU로 직접 고른 경우에도 실패하면 Supertonic으로 바꾸기 전에 CPU로 한 번 더 연다.
- iPadOS(iPad mini, Safari, WebGPU 있음): 자동일 때 iOS는 CPU로 연다(설계대로 `CPU — requested`). 로드 1.9초, 생성 3.9배, 끊김 0.

## WebGPU 제거 (2026-12-15, 3.3.0)
- 결정(사용자): 3.2.9 배포 뒤 WebGPU 장애 보고가 많고 CPU로는 잘 된다고 해서, Phonon은 `device: 'cpu'`로 고정했다. 위의 실패 기억(`bo-tts-phonon-gpu-failed`)과 CPU 재시도는 지웠다.
- Phonon 불러오기에 실패해 Supertonic으로 넘어간 경우도 자동이면 CPU로 연다(`switchToSupertonic`).
- 장애 로그(3.2.9, 삼성 인터넷 31 / Adreno 8xx): WebGPU로 로드는 성공(3.0초)했지만 첫 조각 생성 중 GPU 장치가 끊겼다(`mapAsync ... [Device] is lost`, 로드 약 17초 뒤). 이후 조각이 모두 즉시 실패해 건너뛰어 소리가 나지 않았다. 로드 뒤의 실패라 CPU나 Supertonic으로 넘어가지 않는다. 시작 실패만 기억하던 보완으로는 막을 수 없는 경우였다.
- 관리자가 Supertonic 3을 직접 고른 경우의 WebGPU는 그대로 둔다(CPU에서 느림). 벤더 파일 `static/lib/phonon-tts/gpu/`는 `worker.js`가 import하므로 지우지 않는다.

## 미러 릴리스 (2026-12-14)
- BookOasis_stable 릴리스 `phonon-40m-ko-465cbb0`(Latest 아님, `v*` 태그가 아니라 Docker 빌드 없음)에 3개 파일을 올렸다.
- 확인(실측): 로그인 없이 받은 세 파일의 sha256이 코드 고정값과 같다. .21 서버(토큰 없음)가 미러에서 받아 확인을 통과했다(모델 6.5초).

## 한국어 수량·시각 읽기 규칙 검토 (2026-12-15, 3.3.1)
출처: 다모앙 AI 게시판 글 12261의 이식용 규칙(시각 `H:MM`, 1~99 + 고유어 단위). 규칙을 그대로 옮겨 돌린 결과다(실측).

- 게시글의 검증 예문 중 수량·시각 변환은 모두 기대대로 나온다(특수문자 무음 단계는 돌리지 않음).
- Phonon 내장 정규화(`lang: 'ko'`)가 모델에 넘기는 글자를 `Preparer.plan()` 토큰으로 확인했다.
  - 바꾸는 것: 소수(`3.5` → `삼 점 오`), 금액의 쉼표(`1,250원` → `1250 원`), 전화번호(한 자리씩 띄움).
  - 숫자 그대로 넘기는 것: `3명`, `20살`, `3:40`, `16:9`, `3시 30분`. 모델이 이를 어떻게 읽는지는 청취로만 알 수 있다.
  - 잘못 바꾸는 것: `2~3명` → `2 약 3명`.
- 규칙을 그대로 넣으면 틀리는 것:
  - 차례·번호: `제3장` → `제세 장`, `1번 출구` → `한 번 출구`, `3번 버스` → `세 번 버스`
  - 다른 단어의 앞부분: `3개월` → `세 개월`, `6개국` → `여섯 개국`, `20대 남자` → `스무 대 남자`, `5대 강국` → `다섯 대 강국`, `5달러` → `다섯 달러`
  - 범위와 장절: `1-2명` → `1-두 명`, `요한복음 3:16` → `세 시 십육 분`
- 특수문자를 모두 공백으로 바꾸는 단계는 쓰지 않는다. `…`, `%`, `~`, 따옴표가 사라진다.
- 결정(사용자, 2026-12-15): 범위를 작게, 확실한 것만 넣는다. 3.3.1에서 `phononText()` → `koreanCounts()`로 구현했다.
  - 단위는 `명`·`살`(99까지), `시간`(24까지), `시`(12까지)만. `번·장·대·권·쪽`과 `개·마리·잔` 등은 넣지 않았다.
  - `H:MM`은 바로 앞에 `오전·오후·새벽·아침·점심·저녁·밤·낮`이 있을 때만. 성경 장절과 점수를 피하려는 것이라, 단독 `3:40`은 그대로 넘어간다.
  - 물결표 범위: `2~3명` → `두세 명`, `3~5명` → `세 명에서 다섯 명`, 그 밖의 숫자 범위는 `에서`(`100~200명` → `100에서 200명`).
  - Supertonic 조각 키가 바뀌지 않도록 `speakableText()`에는 넣지 않았다.
