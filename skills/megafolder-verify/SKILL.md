---
name: megafolder-verify
description: Verify a MegaFolder AI release using a fresh local workspace, offline regressions, exact quotes, the Korean browser workflow and a clean handoff. Never treats saved examples as live model results.
---

# MegaFolder 검증 절차

이 파일은 프로젝트용으로 새로 작성한 재사용 지침이다. 앱 구동에는 필요하지 않다.

1. 원본과 승인 기록을 보존한다. 쓰기 가능한 비동기화 로컬 경로에 새 폴더를 만들고 배포 ZIP을 푼다. 개인 DB를 복사하지 않는다.
2. Python 3.12에서 `py -3.12 -B -X utf8 -m unittest discover -s tests -v`와 `py -3.12 -B -X utf8 -m tools.evaluate`를 실행한다. 현재 측정 결과에서 성공·실패·건너뜀을 집계한다.
3. 앱을 `MegaFolder_AI.cmd`로 실행한다. 주소가 127.0.0.1인지 확인한다. 가상 예제마다 새 프로젝트를 사용한다. 변경 입력 전의 연결을 기록한 뒤 요청을 승인하고 근거 경로와 해당 버전의 원문을 대조한다.
4. 단서 삭제와 교체, 이름 가림 조건을 따로 실행한다. 정답 파일, 이전 판정, 다른 프로젝트 본문은 요청에 넣지 않는다. 앱 원문과 근거를 먼저 확정하고 기준표는 별도 채점 단계에서만 읽는다.
5. 한 버전을 수정해 새 이력으로 저장하고 이전 승인본을 확인한다. 검토용 ZIP의 포함·제외 사유, 압축 무결성, 원문 해시를 점검한다. 미해결 상태에서 확정 인계가 차단되는지 확인한다. 종료 후 다시 실행해 승인 메모와 현재 버전을 확인한다.
6. 인증 검사는 필요한 경우에만 인자 없는 `MegaFolder_Check.py`로 수행한다. 로그인 성공이나 모의 응답은 모델 성공으로 집계하지 않는다. 공식 사용량 화면, 개인 계정, 비용, 네트워크, 전달 범위 중 하나라도 확인되지 않으면 실 요청을 시작하지 않는다.
7. 배포본은 허용 목록에서 만들고 개인 경로, 인증 자료, DB, 캐시, 후속 ZIP, 로그를 검사한다. 새 폴더에서 재검증한 뒤 파일 크기와 SHA-256을 기록한다. 게시·제출·공유는 사용자 권한 범위를 따른다.
