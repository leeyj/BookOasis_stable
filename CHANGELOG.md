# CHANGELOG
## v3.3.6
- (fix) MariaDB: 스캔 중에 웹 서버가 자동으로 새로 뜨면 스캔이 끝날 때까지 몇 분씩 응답하지 않던 문제 수정 | MariaDB: when the web server restarted itself during a scan, it did not respond for minutes until the scan finished. Fixed
- (fix) MariaDB: 새벽 표지 추출·영상 정보 검사가 도는 동안 DB 테이블을 잡아 두지 않게 수정 | MariaDB: the background cover and video checks no longer hold database tables while they run
## v3.3.5
- (fix) 홈 '선호 장르 통계'가 장르가 아니라 파일 형식 비율을 보여 주던 문제, '현재 읽는 중'에 작가가 비던 문제 수정 | The home "genre" card showed file formats instead of genres, and "currently reading" had no author. Both fixed
- (fix) 홈 '현재 읽는 중'의 EPUB 진행률이 일부 책에서 표지 진행 막대와 다르던 문제 수정 | EPUB progress in "currently reading" on the home screen could differ from the bar on the cover
- (fix) 오디오북·영상의 전체 진행률이 틀리던 문제 수정: 앞 트랙·강의의 길이를 빼고 계산하고 있었음. 길이를 모르는 파일이 있으면 몇 번째인지로 계산(홈, 상세 화면) | Overall progress of audiobooks and video courses was wrong because earlier tracks were not counted. If some lengths are unknown, it now goes by track position (home and detail screens)
- (ui) 라이트 테마에서 연속 독서 점과 목표 원의 바탕이 안 보이던 문제 수정, 기본 테마의 흐린 글자를 더 밝게 | Light theme: the empty streak dots and goal ring track are visible again. Default theme: muted text is brighter
## v3.3.4
- (security) 타치요미/미혼용 주소(/app-opds)의 파일 받기가 카테고리·다운로드 권한과 열람 등급을 확인하지 않던 문제: 이제 /opds 받기와 같은 규칙을 적용(로그인은 전에도 필요했음) | File downloads on the Tachiyomi/Mihon address (/app-opds) did not check category permission, download permission or content rating. They now follow the same rules as /opds downloads (sign-in was already required)
- (fix) `ADD_PLUGIN`을 맞게 설정해도 비공개 플러그인이 켜지지 않던 문제: 플러그인이 부르는 확인 API가 로그인을 요구하고 있었음. 플러그인은 고칠 필요 없음 | Private plugins stayed off even with `ADD_PLUGIN` set correctly, because the check API they call required a login. No plugin changes are needed
- (fix) 구글 드라이브 링크 카테고리에서 여러 권을 표지 스캔하면 403으로 실패하던 문제: 연결된 rclone 리모트로 받고, 403이 3번 이어지면 중단 | Scanning covers for many books in a Google Drive link category failed with 403. Files now download through the linked rclone remote, and the scan stops after three 403s in a row
- (viewer) 만화를 여는 도중에 닫으면 앞 책의 장수가 저장되어, 끝에서 이미지 오류가 나거나 마지막 몇 장이 안 보이던 문제 수정 | Fixed closing a comic while it was still opening saving the previous book's page count, which caused image errors at the end or hid the last pages
- (log) 만화 쪽을 불러오지 못하면 요청한 쪽과 저장된 장수·실제 장수를 서버 로그에 한 줄로 남김(`[PAGE-FAIL]`) | When a comic page fails to load, the server log gets one `[PAGE-FAIL]` line with the requested page and the stored and actual page counts
- (docs) API 문서를 현재 코드에 맞춤: 틀린 파라미터·응답·권한 설명 수정, 빠진 엔드포인트 추가 | API docs brought in line with the code: wrong parameters, responses and permissions fixed, missing endpoints added
