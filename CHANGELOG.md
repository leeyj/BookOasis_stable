# CHANGELOG
## v3.3.4
- (security) 타치요미/미혼용 주소(/app-opds)의 파일 받기가 카테고리·다운로드 권한과 열람 등급을 확인하지 않던 문제: 이제 /opds 받기와 같은 규칙을 적용(로그인은 전에도 필요했음) | File downloads on the Tachiyomi/Mihon address (/app-opds) did not check category permission, download permission or content rating. They now follow the same rules as /opds downloads (sign-in was already required)
- (fix) `ADD_PLUGIN`을 맞게 설정해도 비공개 플러그인이 켜지지 않던 문제: 플러그인이 부르는 확인 API가 로그인을 요구하고 있었음. 플러그인은 고칠 필요 없음 | Private plugins stayed off even with `ADD_PLUGIN` set correctly, because the check API they call required a login. No plugin changes are needed
- (fix) 구글 드라이브 링크 카테고리에서 여러 권을 표지 스캔하면 403으로 실패하던 문제: 연결된 rclone 리모트로 받고, 403이 3번 이어지면 중단 | Scanning covers for many books in a Google Drive link category failed with 403. Files now download through the linked rclone remote, and the scan stops after three 403s in a row
- (viewer) 만화를 여는 도중에 닫으면 앞 책의 장수가 저장되어, 끝에서 이미지 오류가 나거나 마지막 몇 장이 안 보이던 문제 수정 | Fixed closing a comic while it was still opening saving the previous book's page count, which caused image errors at the end or hid the last pages
- (log) 만화 쪽을 불러오지 못하면 요청한 쪽과 저장된 장수·실제 장수를 서버 로그에 한 줄로 남김(`[PAGE-FAIL]`) | When a comic page fails to load, the server log gets one `[PAGE-FAIL]` line with the requested page and the stored and actual page counts
- (docs) API 문서를 현재 코드에 맞춤: 틀린 파라미터·응답·권한 설명 수정, 빠진 엔드포인트 추가 | API docs brought in line with the code: wrong parameters, responses and permissions fixed, missing endpoints added
