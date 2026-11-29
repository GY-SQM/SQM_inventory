---
name: sqm-release-review
description: "SQM 재고관리 시스템(GY-SQM/SQM_inventory)의 새 버전(vX.Y.Z.W)을 릴리스하거나 직원 PC에 배포·ZIP 공유하기 직전에 사용. 전체 테스트·CI 게이트 → 서브에이전트 4명 독립 검수 → 수정·회귀 → docs/verify-report.md 기록 → 릴리스 게이트 순서로 진행한다. main 직접 push·태그 생성·배포는 대표 승인 후에만."
---

# SQM 재고관리 시스템 출시 전 독립 검수

저장소: `GY-SQM/SQM_inventory` — PyWebView(데스크톱 창) + FastAPI(로컬 백엔드) + Web UI(frontend), Windows 전용 실행.
상위 기준(이 스킬보다 우선): `CLAUDE.md`, `AGENTS.md`(VERIFY·AUDIT·SWEEP), `docs/release-checklist.md`.
**검증 완료 ≠ 배포 승인 ≠ 배포 완료.** 이 스킬은 "검증 완료"와 기록까지만 한다.

## 0. 변경 마감과 기준선
- `git status`, `git log --oneline -5` 로 이번 판 변경이 모두 브랜치에 커밋됐는지 확인한다. 남의 미커밋 변경·실DB·로그·백업은 건드리지 않는다.
- 이번 판 버전(`version.py` 의 `VERSION` = `__version__`)과 `RELEASE_NOTES_vX.Y.Z.W.md` 를 정한다.
- 1절을 먼저 한 번 돌려 기준선(통과·실패 수)을 `docs/verify-report.md` 에 적는다.

## 1. 전체 테스트·CI 게이트 (모두 실제 실행, 종료 코드 기록)
리눅스 세션 기준(Windows 는 `\` 경로). GUI 는 리눅스에서 못 띄우므로 pytest + 엔진/백엔드 로직으로 검증한다.
```bash
pip install -r requirements-test.txt
python -m pytest tests/ -q --deselect tests/test_phase1_db_index.py::test_real_db_has_indexes   # 실DB 의존 1개만 제외
python -m py_compile scripts/check_release_version.py
node --check frontend/js/sqm-core.js
git grep -n "window.confirm(" -- frontend ; test $? -eq 1 && echo "PASS: no direct window.confirm"
python scripts/check_release_version.py --release vX.Y.Z.W     # 이미 태그가 있으면 FAIL 이 정상(새 번호를 쓸 것)
```

## 2. 보안·개인정보 점검 (AUDIT)
```bash
python3 -I .claude/skills/page-source-check/scripts/scan.py .     # 폴더 점검: 비밀키, .env 깃 추적·이력, 로그, 사용량 제한
rg -n "api[_-]?key|secret|password|token|Bearer " .
rg -n "os\.system|shell=True|pickle\.load|yaml\.load|eval\(|exec\(" .
rg -n 'f".*SELECT|% .*SELECT|\.format\(.*SELECT' .
git ls-files | rg "config_local|settings.ini$|logs/|data/db/|backup/"
```
- 통과 기준: **높음 0, 비밀키 0, 키 파일·DB·로그·백업 미추적.**
- 알려진 참고(2026-11-29 기준): page-source-check 의 '작업 메모'·'HTML 주석'은 대부분 frontend 개발 주석이다.
  앱은 사용자 PC 의 로컬 창에서만 열려 공개 웹보다 위험이 낮다. 단, 같은 망(LAN) 접속을 허용하는 기능(`security/allowed_pcs.json`)이
  켜져 있으면 다른 PC 에서도 소스가 보이므로, 고객사명·단가·개인 연락처가 든 주석은 지운다.

## 3. 독립 검수 — 서브에이전트 4명을 한 메시지에서 동시에 띄운다
공통 지시: 저장소 파일 수정 금지(실험은 스크래치 폴더, 실DB 대신 임시 DB 복사본), 재현된 결함만 보고
(심각도 high/med/low, file:line, 한 줄 설명, 재현 명령·출력, 수정 제안), 600단어 이내, 결론을 미리 알려 주지 않는다.

| 검수자 | 범위 |
|---|---|
| 재고 로직·데이터 | engine_modules·features: 입고/출고/할당/취소/확정이 트랜잭션인지, 불변식 `initial_weight = current_weight + picked_weight`(±1kg), LOT 중복·누락, 대량 변경 전 백업, 테스트가 실DB 에 쓰지 않는지 |
| 백엔드·보안 | backend(FastAPI): 입력 검증, SQL 파라미터 사용, 파일 경로 탈출, 위험 API(2절 rg), 오류 응답에 경로·스택 노출, 허용 PC 목록(`security/`) 우회, 로그에 개인정보 |
| 화면·흐름 | frontend: 바뀐 화면의 로딩·정상·빈 값·오류 상태, `sqmConfirmAsync` 사용(직접 `window.confirm` 금지), 주요 업무 흐름 처음부터 끝까지(코드·테스트 기준), 콘솔 출력에 고객 데이터 |
| 배포·버전 | `version.py`·RELEASE_NOTES·태그 일치(`check_release_version.py`), `requirements*.txt`, `run.bat`/`SQM.vbs`/`r1.vbs` 진입점이 `main_webview.py` 인지(삭제된 레거시 진입점 재도입 금지), `settings.ini.template` 과 실제 설정 분리, 배포 ZIP 에 DB·로그·백업·키가 빠지는지 |

## 4. 처리 (SWEEP)
- 높음·중간: 고치고 `tests/` 에 회귀 테스트를 추가한다. 새 테스트는 **고치기 전 코드에서 실패하는지** 확인한다
  (`git show HEAD:<파일>` 을 임시 복사본에 넣어 실행).
- 낮음: 고치거나 미룬 이유를 기록한다.
- 버그 하나를 고치면 같은 패턴을 `rg` 로 저장소 전체에서 찾아 함께 점검하고, "추가 없음" 또는 고친 목록을 기록한다.
- 수정 후 1·2절을 다시 돌린다.

## 5. 3차 독립 인수 검증
- 수정에 참여하지 않은 서브에이전트 1명에게 `git diff <이전 커밋> HEAD` 와 1·2절 명령을 주고 ACCEPT/REJECT 판정을 받는다.
- REJECT 면 4절로 돌아간다. 반복 횟수와 남은 문제를 기록한다.

## 6. 기록 (VERIFY)
`docs/verify-report.md` 에 추가하고, `docs/release-checklist.md` 1~7절 체크 결과를 붙인다:
- 실행한 명령·출력 요약·PASS/FAIL(1·2절), 고친 것과 회귀 테스트(고치기 전 실패/고친 후 통과), 미룬 것과 이유, 독립 인수 판정
- 마지막 줄: `결론: PASS — 릴리스/공유 가능` 또는 `결론: HOLD — <차단 사유>`

## 7. 릴리스 (대표 승인 후에만)
- 변경은 **브랜치 → PR → `SQM CI / CI / test` 통과 → 병합**. `main` 직접 push 금지(긴급 시 `docs/verify-report.md` 에 사유 기록).
- 태그·GitHub Release 생성, 직원 PC 배포, ZIP 공유는 대표 승인 후. 이 환경에서 태그 push 가 막히면 우회하지 말고
  대표에게 GitHub Releases 에서 만들어 달라고 요청한다(Tag 와 Target 커밋을 알려 줌). Release Gate 워크플로(`release-gate.yml`)를 그 태그로 실행한다.
- 직원 PC 업데이트는 업무 시간 밖에, 실DB 백업 후 진행한다.

## 8. 보고
Ruby 형식: [질문]·[의도]·[답변], 질문·답변 시각, 디버깅 프로토콜 7단계
(문제 정의·직접 원인·구조적 원인·수정 우선순위·코드 수정·테스트·재발 방지) + 필수 점검(죽은 코드, UI/로직 분리, 예외 처리 누락).
