# UI 프리젠테이션 레이어

- **문서 경로**: `src/ui/CLAUDE.md`
- **레이어**: 프리젠테이션 (PySide6 UI)
- **역할**: 데스크톱 UI 구성요소의 책임과 코어 레이어와의 상호작용을 정리합니다.

## 책임 범위
- 사용자에게 연결 프로필, 마이그레이션 진행 상황, 로그를 시각적으로 제공합니다.
- PySide6 시그널/슬롯을 통해 코어 워커와 비동기 통신을 조율합니다.
- 다이얼로그를 통해 입력 검증과 단계별 설정을 지원합니다.

## 주요 구성요소
- `main_window.py`: 애플리케이션 메인 창. 프로필 목록, 이력 테이블, 툴바를 구성하고 사용자 이벤트를 처리합니다.
- `theme.py`: 색·서체·간격 디자인 토큰과 전역 QSS를 만듭니다. `main.py`가 qdarkstyle 위에 덧씌웁니다.
- `dialogs/connection_dialog.py`: 소스/대상 엔드포인트 연결 정보를 입력받고 탭 안에서 바로 검증합니다.
- `dialogs/migration_wizard_dialog.py`: PostgreSQL → PostgreSQL COPY 마이그레이션 3단계 마법사입니다.
- `dialogs/file_archive_migration_dialog.py`: PostgreSQL ↔ File Archive 마이그레이션 3단계 마법사입니다.
- `dialogs/migration_wizard_base.py`: 두 마법사의 공통 기반 `MigrationWizardBase` — 이동·닫기·실행 로그·범위 페이지의 공통 규칙.
- `dialogs/partition_list.py`: `PartitionSummary`와 `PartitionListMixin` — 파티션 목록의 그리기·이름 필터·일괄 선택·선택 합계.
- `dialogs/history_dialog.py`: 작업 이력을 조회합니다(modeless 싱글톤).
- `dialogs/log_viewer_dialog.py`: 실시간 로그와 이력을 확인하는 창을 제공합니다.
- `dialogs/scan_host.py`: 조회(scan) 골격 — `ScanHostMixin`(세대·수명·재진입),
  `format_row_count()`(추정치 표기), `PARTITION_DISPLAY_LIMIT`, `build_log_retention_hint()`,
  `build_table_type_group()`('마이그레이션 항목' 박스), 재개 잠금(`_lock_options_for_resume()` / `_unlock_options_for_new_run()`).
- `widgets/instruments.py`: 두 마법사가 공유하는 계기 위젯 — `StatusLamp`(상태 램프), `StepRail`(단계 표시), `MetricReadout`(속도/ETA 등 수치).
- `widgets/sections.py`: 마법사의 설정 박스 `build_section()`, 페이지 바탕 `build_page()`, 항목 타일 `OptionTile`.

## 두 마법사의 공용 코드 규칙
두 마법사는 같은 3단계 창입니다. 같은 규칙을 창마다 따로 적으면 한쪽만 고쳐져 어긋납니다
(재개 잠금이 DB 마법사에만 있던 것이 그 예입니다).

```text
MigrationWizardDialog ─┐
                       ├─ MigrationWizardBase ─┬─ PartitionListMixin  (목록 표시·선택)
FileArchiveMigration ──┘                       ├─ ScanHostMixin       (조회 세대·수명, 재개 잠금)
Dialog                                         └─ QDialog
```

- 두 마법사에서 **논리가 같은** 동작은 `MigrationWizardBase`나 믹스인에 한 번만 둡니다. 창마다 다른 값은
  클래스 상수(`CLOSE_BLOCKED_TEXT`, `ACTIVE_RUN_STATES`)나 훅(`_source_label()`, `_table_type_tooltip()`,
  `_is_completed_like()`, `_fill_partition_items()`)으로 냅니다.
- 이름이 같아도 **판단이 다른** 메서드는 합치지 않습니다: `start_migration`, `go_next`, `_update_nav_state`,
  `discover_partitions`, `check_target_completed`, `_on_target_check_finished`, `_on_table_type_changed`,
  `_set_run_state`, `_fill_partition_items`. 아카이브에는 '완료여부 확인' 게이트(`_selection_verified`)가 있고
  DB 마법사에는 일시정지·COPY 모드·이전 완료 기록이 있습니다. 합치려면 동작 결정이 먼저입니다.
- 워커·이력 관리자를 **만드는** 코드는 각 창 모듈에 둡니다. 테스트가 그 모듈의 이름
  (`HistoryManager`, `CheckpointManager`, 워커 클래스, `prompt_archive_security`)을 바꿔 끼웁니다.
- 새 모듈 이름을 `wizard_`·`bench_`로 시작하게 짓지 않습니다. `.gitignore`의 `wizard_*.py`·`bench_*.py`에 걸려 추적되지 않습니다.
- 확인: `tests/ui/dialogs/test_wizard_shared_behaviour.py`가 같은 테스트를 세 종류의 창(DB, 아카이브 내보내기·가져오기)에
  돌립니다. 닫기와 조회 슬롯은 Qt를 거쳐(Esc, 창 닫기, 실제 시그널) 확인합니다. 공용 코드에 동작을 더하면 여기에 테스트를 더합니다.
- 테스트에서 실행 상태를 'running'으로 둔 창은 `qtbot.addWidget(dlg, before_close_func=...)`로 닫히기 전에 되돌립니다.
  그러지 않으면 pytest-qt가 창을 닫을 때 실제 경고 창이 떠서 테스트가 멈춥니다.

## 조회(scan) 규칙
탐색·대상 확인·검증은 DB를 오래 붙잡으므로 반드시 `src/core/scan_workers.py`의 워커로 돌리고,
`ScanHostMixin`을 통해 관리합니다. 직접 동기 호출하거나 `QApplication.processEvents()`를 쓰지 않습니다.

- **세대**: 조회 조건(날짜·항목)이 바뀌면 `_bump_generation()`을 부릅니다. 결과 시그널의 첫 인자가
  세대이므로 늦게 도착한 결과는 `_is_current_generation(gen)`으로 걸러 버립니다.
  늦은 결과를 버리는 것만으로는 부족합니다 — `_on_scan_generation_changed()`에서 **이미 그려진
  목록도 비웁니다.** 남아 있으면 사용자가 새 조건의 결과로 믿습니다.
- **수명**: 실행 중인 `QThread`의 마지막 파이썬 참조가 사라지면 **프로세스가 죽습니다.** 워커를
  `_scan_workers[kind]`에 넣고, 닫기 경로에서 `_prepare_close()`를 부릅니다. `terminate()`는
  쓰지 않습니다(psycopg 커넥션과 파일 락이 남습니다).
- **재진입**: 시작 전 `_is_scan_inflight(kind)`로 막습니다. `isRunning()`만으로는 `run()`이 끝나고
  결과 슬롯이 아직 안 돈 구간을 놓칩니다.
- 워커 시그널은 **람다로 연결하지 않습니다**. 수신자 QObject가 없어 다이얼로그 파괴 시 자동 해제되지 않습니다.

## 재개(resume) 잠금 규칙
재개의 실행 대상은 원래 계획의 미완료분(`_frozen_selection`)으로 고정됩니다. 범위 페이지의 값은 재개 실행에 쓰이지 않으므로,
바꿀 수 있게 두면 화면과 실행이 어긋납니다.

- '이어서 진행'으로 들어오면 `ScanHostMixin._lock_options_for_resume()`, '새 작업으로 진행'이면 `resume_mode = False` 뒤
  `_unlock_options_for_new_run()`을 부릅니다(`MigrationWizardBase._on_new_run_clicked`). 두 마법사가 같은 구현을 씁니다.
  창마다 더 잠글 위젯은 `_extra_resume_lock_widgets()`로 냅니다.
- 값이 바뀔 때 위젯을 켜는 핸들러는 `resume_mode`면 켜지 않습니다(잠금이 풀립니다):
  `MigrationWizardBase`의 `_sync_scan_buttons()`·`_guard_last_table_type()`, DB 마법사의 `_on_copy_mode_changed()`(배치 크기).
- 날짜를 바꾸는 입력은 모두 잠급니다. 프리셋 버튼(`preset_buttons`)은 잠긴 날짜 칸의 값도 바꿉니다.
- 재개 모드에서는 목록 선택을 실행 대상으로 쓰지 않습니다(`go_next`, `start_migration`, 요약). 고정 목록이 비어 있어도
  목록으로 대신하지 않습니다 — 대신하면 옛 이력 번호로 계획에 없는 파티션이 실행됩니다. 재개 뒤에 도착한 탐색 결과도 버립니다.
- 미완료가 0개인 이력(`check.pending`이 빔)은 재개로 들어가지 않고, 같은 창 재시작에서도 **새 이력을 만들지 않습니다**
  (`MigrationWizardBase._explain_nothing_pending()`, 두 진입점 `_on_resume_clicked`·`start_migration`). 이력 상태는
  건드리지 않습니다 — 완료로 정리하려면 방향별 결과 검증이 먼저입니다(checkpoint `completed`만으로는 부족, `src/core/CLAUDE.md`).
- 에러 처리(중단/건너뛰기)는 이력에 남기고(`migration_history.error_strategy`, 계획 지문에는 넣지 않음) 재개 때
  **원래 값으로 되살린 뒤 잠급니다**(`MigrationWizardBase._restore_error_strategy()` → `_lock_options_for_resume()` 순서).
  재개에서 에러 처리를 바꿀 수는 없습니다. 기록이 없는 이력(이 컬럼 이전)과 모르는 값은 '이어서 진행'을 누른 순간의
  화면 값으로 고정됩니다(창을 열고 바로 재개하면 기본값 '중단'). 미완료 안내에 어떤 값으로 재개하는지 표시합니다.
- 실행을 한 번 시작한 창은 그 실행에 묶입니다(실행 페이지의 '이전'이 꺼짐, `_update_nav_state`).
- 확인: `tests/ui/test_history_guards.py`의 `TestResumeLocksScope`, `TestResumeErrorPolicy`, `TestResumeWithNothingPending`,
  `TestNothingPendingNeverStartsANewRun`, `TestArchiveResumeIgnoresTheList`.

## 숫자 표기 규칙
PostgreSQL 소스의 행 수는 플래너 통계 기반 **추정치**입니다. `format_row_count(count, estimated)`로
표기해 `약 N rows` / `행 수 미상`(통계 없음)을 구분합니다. 0을 `0 rows`로 쓰면 사용자가 빈 파티션으로
읽고 체크를 풉니다. 아카이브 매니페스트의 행 수는 내보낼 때 실측한 값이라 그대로 씁니다.

## 스타일 규칙
- 위젯에서 `setStyleSheet`으로 색을 직접 지정하지 않습니다. `theme.py`의 토큰을 objectName 또는
  `role`/`state` 동적 프로퍼티로 받습니다. (`label.setProperty("role", "hint")`)
- 동적 프로퍼티를 런타임에 바꾸면 `theme.repolish(widget)`을 호출해야 반영됩니다.
- 램프 상태는 `idle`(대기) / `busy`(확인 중·일시정지) / `ok`(정상·실행 중·완료) / `error`(오류·중단) 4가지뿐입니다.
- 한 화면에서 채워진(강조) 버튼은 하나만 둡니다. 나머지는 기본 또는 `variant="chip"`을 씁니다.
- 실행 페이지의 버튼 활성화는 각 핸들러가 아니라 `_set_run_state()` 한 곳에서만 정합니다.

## 범위 페이지 묶음 규칙
- **설정 한 종류가 박스 하나입니다.** 순서는 항목 → 에러 처리·COPY 모드·배치 크기(한 줄에 나란히) → 날짜 범위 → 파티션 찾기 → 파티션 선택.
  한 박스에 여러 설정을 줄로 이어 두면 서로 다른 선택으로 보이지 않아 놓칩니다. 박스 안에 박스를 넣지 않습니다.
- 마법사의 박스는 `widgets/sections.py`의 `build_section()`으로, 페이지 바탕은 `build_page()`로 만듭니다.
  맨 `QGroupBox`·`QWidget`을 쓰면 qdarkstyle 바탕색이 칠해져 박스 안팎이 구분되지 않습니다.
- 두 마법사의 범위 페이지는 `MigrationWizardBase._build_page_scope()` 하나입니다. 창마다 더 있는 설정은
  `_create_extra_setting_sections()`로 냅니다. 위젯을 만들고 초기값을 넣은 **뒤에** 시그널을 연결합니다.
- 항목은 `OptionTile`입니다(칸 전체가 눌림). 마지막 남은 항목은 비활성이어도 선택된 모양을 유지하고(`set_pinned`),
  재개 잠금 중에는 강조하지 않고 `resume_lock_notice`를 띄웁니다 — 재개의 실행 대상은 이 체크가 아니라 원래 계획입니다.
- 확인: `tests/ui/dialogs/test_scope_page_grouping.py`.

## 창 크기 규칙
- 창(대화상자·메인 창)은 `resize()`·`setGeometry()` 대신 `widgets/window_sizing.py`의 `resize_within_screen()`을 씁니다.
  고정 픽셀 크기가 화면 가용 영역(작업 표시줄·배율 반영)보다 크면 맨 아래 버튼 줄이 화면 밖으로 나갑니다.
- 크기는 두 번 맞춰집니다. 만들 때는 테두리 여유(`FRAME_ALLOWANCE`)를 두고 줄이고, 표시 직후에는 실제 테두리·실제 화면으로
  다시 확인합니다(처음 표시: 여유가 있으면 스크롤이 없어질 만큼 키움 / 표시할 때마다: 화면보다 크면 줄이고 밖으로 나갔으면 옮김).
- 내용이 화면보다 클 수 있는 창은 내용을 `ScrollablePage`로 감싸고, UI를 다 만든 뒤
  `resize_within_screen(..., fit_content=True)`를 부릅니다. 감싸지 않으면 레이아웃 최소 크기 아래로 줄지 않아 화면을 넘습니다
  (마법사 단계 페이지, 연결 설정 창의 탭).
- **누르지 못하면 작업이 막히는 버튼(이동 버튼 줄, 실행 페이지의 시작·일시정지·작업 취소, 저장/취소)은 스크롤 영역 밖에 둡니다.**
- 테스트에서 창 크기를 픽셀 값으로 단정하지 않습니다. 내용 크기는 글꼴·플랫폼(Windows/macOS/offscreen)마다 다릅니다.
- 확인: `tests/ui/dialogs/test_dialog_fits_screen.py`(1080p 100/125/150% 가용 크기), `tests/ui/test_window_sizing.py`.
  페이지에 위젯을 추가하면 이 테스트로 봅니다. `make test`(macOS 플랫폼)와 `QT_QPA_PLATFORM=offscreen` 둘 다 통과해야 합니다.

## 실행 상태 전파
두 마법사는 실행 여부가 바뀔 때 `migration_running_changed(bool)`를 발행하고, `MainWindow`가
`set_migration_running()`으로 받아 트레이에 전달합니다. 트레이는 이 값으로 실행 중 아이콘을
바꾸고 종료 시 되묻습니다.

- 발행은 **`_set_run_state()` 안에서만** 합니다. 각 핸들러에서 따로 알리면 한 경로만 빠져도
  트레이가 계속 '실행 중'으로 남습니다.
- 다이얼로그는 트레이를 직접 알지 않습니다. 직접 알면 창을 띄우는 쪽마다 배선을 다시 해야 합니다.
- `MainWindow.start_migration()`은 `exec()`가 어떻게 끝나든 `finally`에서 실행 표시를 내립니다.

## 이벤트 흐름
1. `MainWindow`가 `ProfileManager`, `HistoryManager`를 이용해 초기 데이터를 채웁니다.
2. 사용자가 버튼을 누르면 대응하는 다이얼로그가 열리고, 입력이 완료되면 코어 워커 실행 시그널을 발행합니다.
3. 워커에서 발생한 진행률/로그 시그널을 받아 UI 요소를 업데이트하고, 사용자 조작(일시정지, 재개)을 워커에 전달합니다.

## 협력 모듈
- `src/models`: UI가 표시하는 데이터 모델과 CRUD 동작을 제공합니다.
- `src/core`: 마이그레이션 워커가 시그널을 통해 UI로 결과를 전달합니다.
- `src/utils.enhanced_logger`: UI 로그 창에 출력할 메시지 포맷팅을 담당합니다.
