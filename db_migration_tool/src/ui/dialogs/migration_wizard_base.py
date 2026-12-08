"""두 마법사의 공통 기반 — 3단계 창의 이동·닫기·실행 로그와 범위 페이지의 공통 규칙.

DB 마법사(`MigrationWizardDialog`)와 파일 아카이브 마법사(`FileArchiveMigrationDialog`)는
같은 3단계 창이다. 두 창에서 **논리가 같은** 것을 여기 한 번만 적는다. 같은 규칙을 창마다
따로 적으면 한쪽만 고쳐져 어긋난다(재개 잠금이 DB 마법사에만 있던 것이 그 예다).

상속 구조
    MigrationWizardBase
      ├─ PartitionListMixin   파티션 목록의 표시·선택 (partition_list.py)
      ├─ ScanHostMixin        조회(scan)의 세대·수명, 재개 잠금 (scan_host.py)
      └─ QDialog

여기 두지 않는 것: 실행 시작, '다음' 이동, 탐색 시작, 대상 확인, 실행 상태 표시처럼 창마다
판단이 다른 것. 아카이브에는 '완료여부 확인' 게이트가 있고, DB 마법사에는 일시정지·COPY 모드·
이전 완료 기록이 있다. 이름이 같다고 합치면 한쪽의 판단이 사라진다.

워커와 이력 관리자를 **만드는** 코드도 각 창 모듈에 둔다. 테스트가 그 모듈의 이름
(`HistoryManager`, `CopyMigrationWorker` 등)을 바꿔 끼운다.

쓰는 쪽이 정하는 것
- 클래스 상수: `CLOSE_BLOCKED_TEXT`, `CHECK_COMPLETED_TEXT`, 필요하면 `ACTIVE_RUN_STATES`
- 위젯·상태: 아래 클래스 본문의 형 선언
- 메서드: `_update_step_ui()`, `_update_nav_state()`, `_set_run_state(state)`,
  `_source_label()`, `_target_label()`, `_table_type_tooltip(table_type)`,
  `_create_extra_setting_sections()`(창마다 더 있는 실행 설정 박스), 그리고 PartitionListMixin·ScanHostMixin이 요구하는 것
"""

from __future__ import annotations

import html
from datetime import date, datetime, timedelta

from PySide6.QtCore import QDate, QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QButtonGroup,
    QDateEdit,
    QDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from src.core.base_migration_worker import BaseMigrationWorker
from src.core.table_types import TableType
from src.models.history import ERROR_STRATEGIES, CheckpointManager, MigrationHistoryItem
from src.ui.dialogs.partition_list import PartitionListMixin
from src.ui.dialogs.scan_host import ScanHostMixin, build_table_type_group
from src.ui.theme import TEXT_MUTED, log_color
from src.ui.widgets import OptionTile, StatusLamp, build_page, build_section
from src.utils.enhanced_logger import log_emitter


def to_qdate(d: date) -> QDate:
    return QDate(d.year, d.month, d.day)


class MigrationWizardBase(PartitionListMixin, ScanHostMixin, QDialog):
    """3단계 마법사 창의 공통 동작."""

    # 실행 중에 닫으려 할 때 보여 줄 문구.
    CLOSE_BLOCKED_TEXT = ""
    # 창을 닫을 수 없는 실행 상태. 일시정지를 지원하는 창은 "paused"를 더한다.
    ACTIVE_RUN_STATES: tuple[str, ...] = ("running",)
    # 대상 확인 버튼의 글.
    CHECK_COMPLETED_TEXT = "완료여부 확인"

    # 쓰는 쪽이 만든다. 값 없이 형만 적어 둔다.
    pages: QStackedWidget
    log_text: QTextEdit
    source_lamp: StatusLamp
    target_lamp: StatusLamp
    connection_hint: QLabel
    incomplete_group: QGroupBox
    table_type_checkboxes: dict[TableType, OptionTile]
    stop_on_error_radio: QRadioButton
    skip_on_error_radio: QRadioButton
    start_date_edit: QDateEdit
    end_date_edit: QDateEdit
    preset_buttons: list[QPushButton]
    discover_btn: QPushButton
    check_completed_btn: QPushButton
    discover_status: QLabel
    checkpoint_manager: CheckpointManager
    run_state: str
    error_strategy: str
    resume_mode: bool
    history_id: int | None
    worker: BaseMigrationWorker | None
    _frozen_selection: list[str]

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        # theme.py가 이 이름으로 마법사 안의 라벨·페이지 바탕을 정한다.
        self.setProperty("role", "wizard")

    # ── 쓰는 쪽에서 구현 ─────────────────────────────────────
    def _update_step_ui(self) -> None:
        raise NotImplementedError

    def _update_nav_state(self) -> None:
        raise NotImplementedError

    def _set_run_state(self, state: str, detail: str = "") -> None:
        raise NotImplementedError

    def _source_label(self) -> str:
        raise NotImplementedError

    def _target_label(self) -> str:
        raise NotImplementedError

    def _on_table_type_changed(self, _state: int) -> None:
        raise NotImplementedError

    def discover_partitions(self) -> None:
        raise NotImplementedError

    def check_target_completed(self) -> None:
        raise NotImplementedError

    def _table_type_tooltip(self, table_type: TableType) -> str:
        """항목 체크박스의 설명. 만들 때와 '마지막 항목' 잠금을 풀 때 같은 글을 쓴다."""
        raise NotImplementedError

    # ── 페이지 구성 ─────────────────────────────────────────
    def _create_connection_status_widget(self) -> QWidget:
        # QFrame + objectName 선택자를 쓴다. `QWidget {...}` 선택자는 자식 QLabel까지
        # 매칭되어 라벨마다 테두리가 그려지므로 쓰지 않는다.
        rail = QFrame()
        rail.setObjectName("statusRail")
        layout = QHBoxLayout(rail)
        layout.setContentsMargins(12, 10, 12, 10)

        self.source_lamp = StatusLamp(self._source_label())
        self.target_lamp = StatusLamp(self._target_label())
        self.source_lamp.set_state("busy", "확인 중...")
        self.target_lamp.set_state("busy", "확인 중...")

        layout.addWidget(self.source_lamp)
        layout.addSpacing(30)
        layout.addWidget(self.target_lamp)
        layout.addStretch(1)
        return rail

    # 2단계 범위 페이지. 설정 한 종류가 박스 하나이고, 박스는 모두 같은 층에 둔다.
    # 각 박스는 위젯을 만들고 초기값을 넣은 **뒤에** 시그널을 연결한다. 먼저 연결하면 초기값을
    # 넣는 순간 아직 없는 위젯(이동 버튼 등)을 쓰는 슬롯이 불린다.
    def _build_page_scope(self) -> QWidget:
        page = build_page()
        layout = QVBoxLayout(page)
        layout.setSpacing(8)

        self.resume_lock_notice = QLabel(
            "이어서 진행 중입니다. 실행 대상은 원래 작업의 미완료 파티션으로 고정되어 있고, "
            "아래 항목·파티션 선택은 쓰이지 않습니다."
        )
        self.resume_lock_notice.setProperty("role", "lampText")
        self.resume_lock_notice.setProperty("state", "busy")
        self.resume_lock_notice.setWordWrap(True)
        self.resume_lock_notice.setVisible(False)
        layout.addWidget(self.resume_lock_notice)

        items_section, self.table_type_checkboxes = build_table_type_group(
            self._on_table_type_changed, tooltip_for=self._table_type_tooltip
        )
        layout.addWidget(items_section)

        settings_row = QHBoxLayout()
        settings_row.setSpacing(8)
        settings_row.addWidget(self._create_error_section(), 1)
        for section in self._create_extra_setting_sections():
            settings_row.addWidget(section, 1)
        layout.addLayout(settings_row)

        layout.addWidget(self._create_date_section())
        layout.addWidget(self._create_discovery_section())
        layout.addWidget(self._create_partition_section(), 1)
        return page

    def _create_extra_setting_sections(self) -> list[QGroupBox]:
        """'에러 처리' 옆에 나란히 둘 실행 설정 박스. 창마다 다르면 재정의한다."""
        return []

    def _create_error_section(self) -> QGroupBox:
        section, layout = build_section("에러 처리", "파티션 이관 중 오류가 났을 때")
        self.stop_on_error_radio = QRadioButton("중단")
        self.stop_on_error_radio.setToolTip("오류가 발생하면 작업을 중단합니다.")
        self.stop_on_error_radio.setChecked(True)
        self.skip_on_error_radio = QRadioButton("건너뛰기(파티션 단위)")
        self.skip_on_error_radio.setToolTip(
            "오류가 난 파티션은 건너뛰고 다음 파티션을 계속 처리합니다."
        )
        group = QButtonGroup(self)
        row = QHBoxLayout()
        for radio in (self.stop_on_error_radio, self.skip_on_error_radio):
            group.addButton(radio)
            radio.toggled.connect(self._on_error_strategy_changed)
            row.addWidget(radio)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        return section

    def _create_date_section(self) -> QGroupBox:
        section, layout = build_section("날짜 범위")
        section.setToolTip("탐색할 파티션의 날짜 범위를 지정합니다.")

        # 기본은 오늘 하루다. 넓게 잡아 두면 하루치만 옮기려다 날짜를 바꾸지 않았을 때 여러 날
        # 파티션이 한꺼번에 선택된다. 넓은 범위는 프리셋으로 고른다.
        today = to_qdate(datetime.now().date())
        self.start_date_edit = QDateEdit(today)
        self.start_date_edit.setToolTip("파티션 탐색 시작 날짜를 선택합니다.")
        self.end_date_edit = QDateEdit(today)
        self.end_date_edit.setToolTip("파티션 탐색 종료 날짜를 선택합니다.")

        row = QHBoxLayout()
        for text, edit in (("시작", self.start_date_edit), ("종료", self.end_date_edit)):
            edit.setCalendarPopup(True)
            # 날짜가 바뀌면 지금 목록은 무효다. 프리셋 버튼과 재개 모드의 setDate()도
            # 이 시그널을 타므로 한 곳만 걸면 전부 덮인다.
            edit.dateChanged.connect(self._on_scan_condition_changed)
            row.addWidget(QLabel(text))
            row.addWidget(edit)
        row.addSpacing(16)

        self.preset_buttons = []
        for text, days, yesterday in (
            ("오늘", 0, False),
            ("어제", 1, True),
            ("최근 7일", 7, False),
            ("최근 30일", 30, False),
        ):
            btn = QPushButton(text)
            btn.setProperty("variant", "chip")
            btn.setAutoDefault(False)
            btn.setToolTip(f"날짜 범위를 '{text}' 기준으로 빠르게 설정합니다.")
            btn.clicked.connect(
                lambda _checked=False, d=days, y=yesterday: self._set_preset_days(d, y)
            )
            row.addWidget(btn)
            self.preset_buttons.append(btn)
        row.addStretch(1)
        layout.addLayout(row)
        return section

    def _create_discovery_section(self) -> QGroupBox:
        section, layout = build_section("파티션 찾기")
        self.discover_btn = QPushButton("파티션 찾기")
        self.discover_btn.setObjectName("primaryAction")
        self.discover_btn.setToolTip("선택한 항목과 날짜 범위에 해당하는 소스 파티션을 찾습니다.")
        self.discover_btn.clicked.connect(self.discover_partitions)
        self.check_completed_btn = QPushButton(self.CHECK_COMPLETED_TEXT)
        self.check_completed_btn.setToolTip("대상에 이미 데이터가 있는 파티션을 확인합니다.")
        self.check_completed_btn.clicked.connect(self.check_target_completed)
        self.check_completed_btn.setEnabled(False)

        row = QHBoxLayout()
        for btn in (self.discover_btn, self.check_completed_btn):
            btn.setAutoDefault(False)
            row.addWidget(btn)
        self.discover_status = QLabel("날짜/항목을 선택하고 ‘파티션 찾기’를 눌러주세요.")
        self.discover_status.setProperty("role", "hint")
        row.addWidget(self.discover_status)
        row.addStretch(1)
        layout.addLayout(row)
        return section

    def _create_partition_section(self) -> QGroupBox:
        """찾은 파티션 목록과 그 선택 도구. 도구가 다루는 대상과 같은 박스에 둔다."""
        section, layout = build_section("파티션 선택 (체크한 것만 실행)")

        self.select_all_btn = QPushButton("전체 선택")
        self.select_all_btn.setToolTip("보이는 파티션을 모두 선택합니다.")
        self.select_all_btn.clicked.connect(lambda: self._bulk_check(True))
        self.select_none_btn = QPushButton("전체 해제")
        self.select_none_btn.setToolTip("보이는 파티션 선택을 모두 해제합니다.")
        self.select_none_btn.clicked.connect(lambda: self._bulk_check(False))
        self.select_pending_btn = QPushButton("완료 제외 선택")
        self.select_pending_btn.setToolTip("완료로 확인된 파티션을 제외하고 선택합니다.")
        self.select_pending_btn.clicked.connect(self._select_excluding_completed)
        tools = QHBoxLayout()
        for btn in (self.select_all_btn, self.select_none_btn, self.select_pending_btn):
            btn.setProperty("variant", "chip")
            btn.setAutoDefault(False)
            tools.addWidget(btn)
        tools.addSpacing(16)

        self.partition_filter = QLineEdit()
        self.partition_filter.setPlaceholderText("이름으로 거르기 (예: 2608 = 2026년 8월)")
        self.partition_filter.setToolTip(
            "입력한 문자열이 들어간 파티션만 목록에 보여줍니다. "
            "선택 상태는 그대로 유지되고, 전체 선택/해제는 보이는 항목에만 적용됩니다."
        )
        self.partition_filter.setClearButtonEnabled(True)
        self.partition_filter.textChanged.connect(self._apply_partition_filter)
        tools.addWidget(self.partition_filter, 1)
        layout.addLayout(tools)

        self.partition_list = QListWidget()
        self.partition_list.setObjectName("partitionList")
        self.partition_list.setUniformItemSizes(True)
        self.partition_list.itemChanged.connect(self._on_partition_item_changed)
        layout.addWidget(self.partition_list, 1)

        self.partition_count_label = QLabel("총 0개")
        self.partition_count_label.setProperty("role", "fieldTitle")
        self.partition_selected_label = QLabel("선택 0개")
        self.partition_selected_label.setProperty("role", "fieldTitle")
        self.partition_rows_label = QLabel("선택 0 rows")
        self.partition_rows_label.setProperty("role", "muted")
        info = QHBoxLayout()
        info.addWidget(self.partition_count_label)
        info.addSpacing(20)
        info.addWidget(self.partition_selected_label)
        info.addSpacing(20)
        info.addWidget(self.partition_rows_label)
        info.addStretch(1)
        # 색이 아니라 모양으로 구분한다(흑백 화면·색약 환경에서도 읽힌다).
        legend = QLabel("●  실행 대상        ✓  이미 완료된 것으로 보임(기본 해제)")
        legend.setProperty("role", "hint")
        info.addWidget(legend)
        layout.addLayout(info)
        return section

    def _show_resume_lock(self, locked: bool) -> None:
        """재개 잠금을 화면에 드러낸다(잠그고 푸는 것은 ScanHostMixin이 한다)."""
        self.resume_lock_notice.setVisible(locked)
        if locked:
            for tile in self.table_type_checkboxes.values():
                tile.set_pinned(False)

    # ── 이동 ───────────────────────────────────────────────
    def go_back(self) -> None:
        idx = self.pages.currentIndex()
        if idx > 0:
            self.pages.setCurrentIndex(idx - 1)
        self._update_step_ui()
        self._update_nav_state()

    # ── 1단계: 미완료 작업 ───────────────────────────────────
    def _describe_progress(self, history: MigrationHistoryItem) -> str:
        """중단된 작업이 어디까지 갔는지 한 줄로 말한다.

        전체 행 수를 기록하지 않던 시절의 이력은 `total_rows`가 0이다.
        그걸 그대로 쓰면 '1,234 / 0 (rows)'가 되어 진행률이 아니라 오류처럼
        읽힌다. 분모를 모르면 분자만 말한다.
        """
        done = max(
            self.checkpoint_manager.get_processed_rows(history.id or 0),
            int(history.processed_rows or 0),
        )
        planned = int(history.total_rows or 0)
        if planned <= 0:
            return f"{done:,} rows 처리됨"
        percent = min(100, int(done / planned * 100))
        # 분모는 실행 시작 시점의 추정치다. 정확한 값처럼 쓰지 않는다.
        return f"{done:,} / 약 {planned:,} rows ({percent}%)"

    ERROR_STRATEGY_LABELS = {"stop": "중단", "skip": "건너뛰기"}

    def _recorded_error_strategy(self, history: MigrationHistoryItem | None) -> str | None:
        """이력에 남은 에러 처리 값. 기록이 없거나 모르는 값이면 None."""
        value = getattr(history, "error_strategy", None)
        return value if value in ERROR_STRATEGIES else None

    def _describe_error_strategy(self, history: MigrationHistoryItem) -> str:
        """미완료 안내에 넣는 한 줄. 기록이 없으면 빈 문자열(줄을 넣지 않는다)."""
        value = self._recorded_error_strategy(history)
        if value is None:
            return ""
        return f"에러 처리: {self.ERROR_STRATEGY_LABELS[value]}(원래 작업의 설정)\n"

    def _restore_error_strategy(self, history: MigrationHistoryItem | None) -> None:
        """재개 직전: 에러 처리를 원래 작업의 값으로 맞춘다(잠그기 전에 부른다).

        기록이 없는 이력(이 값을 남기기 전에 만든 것)은 화면의 현재 값을 그대로 둔다.
        """
        value = self._recorded_error_strategy(history)
        if value is None:
            return
        radio = self.stop_on_error_radio if value == "stop" else self.skip_on_error_radio
        radio.setChecked(True)  # toggled → _on_error_strategy_changed가 error_strategy를 맞춘다
        self.error_strategy = value

    def _on_new_run_clicked(self) -> None:
        # 아무것도 알려주지 않는 확인 창 대신, 그 자리에서 상태를 바꾼다.
        self.resume_mode = False
        self.history_id = None
        self._frozen_selection = []
        self._unlock_options_for_new_run()
        self._set_run_state("idle")
        self.incomplete_group.setVisible(False)
        self.connection_hint.setText(
            "새 작업으로 진행합니다. 다음 단계에서 날짜와 파티션을 선택하세요."
        )

    def _explain_nothing_pending(self) -> None:
        """계획의 파티션이 모두 완료로 기록된 미완료 이력을 다시 시작하려 할 때 부른다.

        아무것도 실행하지 않고 이력도 건드리지 않는다. 미완료가 0개라고 화면의 목록으로
        새 이력을 만들면 이미 끝난 계획 전체를 다시 실행한다(두 마법사 공통 규칙).
        완료로 정리하지도 않는다 — 이력이 미완료로 남은 이유(마지막 정리 단계의 실패 등)를
        이 창은 알지 못한다.
        """
        self.add_log(
            "미완료 파티션이 없어 시작하지 않았습니다(계획한 파티션이 모두 완료로 기록됨)",
            "WARNING",
        )
        QMessageBox.information(
            self,
            "실행할 파티션 없음",
            "이 작업은 계획한 파티션이 모두 완료로 기록되어 있어 다시 실행할 것이 없습니다.\n\n"
            "아무것도 실행하지 않았고 새 이력도 만들지 않았습니다. "
            "이력은 '미완료' 상태 그대로입니다.\n\n"
            "같은 범위를 처음부터 다시 옮기려면 창을 다시 열어 1단계에서 "
            "'새 작업으로 진행'을 선택하세요.",
        )

    # ── 2단계: 범위 ─────────────────────────────────────────
    def _on_scan_condition_changed(self, *_args) -> None:
        """탐색 조건(날짜·항목)이 바뀌었다.

        여기서 세대를 올리지 않으면, 옛 조건으로 시작한 탐색 결과가 현재
        세대로 통과해 화면을 채운다. 그 목록을 그대로 실행하면 이력에는
        위젯의 **새** 날짜가, 실제로는 **옛** 범위의 파티션이 기록된다.

        이름 필터(`partition_filter`)는 여기 연결하지 않는다. 보기만 거르고
        선택 상태는 건드리지 않으므로, 필터를 칠 때마다 재탐색을 강요하게 된다.
        """
        self._bump_generation()

    def _guard_last_table_type(self) -> None:
        """마지막 하나 남은 항목은 아예 끌 수 없게 한다.

        경고 창을 띄워 되돌리는 대신, 잘못된 상태로 갈 수 없게 막는다.
        """
        only_one = sum(1 for cb in self.table_type_checkboxes.values() if cb.isChecked()) == 1
        for table_type, cb in self.table_type_checkboxes.items():
            lock = only_one and cb.isChecked()
            # 재개 모드에서는 범위가 잠겨 있다(ScanHostMixin._lock_options_for_resume).
            cb.setEnabled(not lock and not self.resume_mode)
            cb.set_pinned(lock and not self.resume_mode)
            cb.setToolTip(
                "최소 1개 항목은 선택되어 있어야 합니다."
                if lock
                else self._table_type_tooltip(table_type)
            )

    def _on_error_strategy_changed(self, _checked: bool) -> None:
        self.error_strategy = "stop" if self.stop_on_error_radio.isChecked() else "skip"

    def _set_preset_days(self, days: int, yesterday: bool = False) -> None:
        today = datetime.now().date()
        if yesterday:
            d = today - timedelta(days=1)
            self.start_date_edit.setDate(to_qdate(d))
            self.end_date_edit.setDate(to_qdate(d))
            return

        if days == 0:
            self.start_date_edit.setDate(to_qdate(today))
            self.end_date_edit.setDate(to_qdate(today))
            return

        start = today - timedelta(days=days - 1)
        self.start_date_edit.setDate(to_qdate(start))
        self.end_date_edit.setDate(to_qdate(today))

    # ── 조회(scan) 훅의 공통 구현 ────────────────────────────
    def _sync_scan_buttons(self) -> None:
        """조회 버튼 활성화를 한 곳에서 정한다.

        각 핸들러가 따로 켜고 끄면 순서에 따라 어긋난다. 예전에는 탐색이
        한 번 실패하면 '완료여부 확인'이 영구 비활성으로 남았다.
        """
        if self.resume_mode:
            # 재개 모드는 옵션이 잠겨 있다.
            return
        busy = self._is_scan_inflight("discover") or self._is_scan_inflight("target")
        self.discover_btn.setEnabled(not busy)
        # '완료여부 확인'은 찾은 파티션이 있을 때만 의미가 있다.
        self.check_completed_btn.setEnabled(not busy and bool(self.discovered_partitions))

    def _set_scan_status(self, text: str) -> None:
        self.discover_status.setText(text)

    def _on_scans_abandoned(self) -> None:
        self.add_log("조회 작업이 멈추지 않아 분리하고 창을 닫습니다", "WARNING")

    def _on_discovery_progress(self, gen: int, done: int, total: int) -> None:
        if not self._is_current_generation(gen):
            return
        self.discover_status.setText(f"파티션 탐색 중... ({done}/{total})")

    def _on_discovery_finished(self) -> None:
        """성공·실패·취소 공통 정리.

        결과 슬롯이 아니라 여기서 버튼을 되돌린다. 예전에는 실패 시
        '완료여부 확인'이 영구 비활성으로 남았다.
        """
        self._mark_scan_finished("discover")
        self._sync_scan_buttons()

        worker = self.sender()
        gen = getattr(worker, "generation", self._scan_gen)
        if self._is_current_generation(gen) and "탐색 중" in self.discover_status.text():
            self.discover_status.setText("파티션 탐색이 중단되었습니다")

        self._update_nav_state()

    # ── 3단계: 실행 ─────────────────────────────────────────
    def _is_running(self) -> bool:
        if self.run_state in self.ACTIVE_RUN_STATES:
            return True
        return bool(self.worker and getattr(self.worker, "is_running", False))

    def _get_processed_rows(self) -> int:
        """이 이력에서 지금까지 옮긴 누적 행 수.

        체크포인트 합계를 쓴다. 워커의 카운터는 실행 1회분만 세므로,
        재개한 뒤 그 값을 이력에 쓰면 진행량이 뒤로 간다.

        둘 중 큰 값을 취한다. 어느 쪽도 실제보다 클 수 없는 하한이다 —
        체크포인트 기록이 조용히 실패하면 합계가 작고, 재개 실행이라면
        워커 카운터가 작다. 진행량을 잃는 쪽으로 틀리지 않게 한다.
        """
        counts = []

        if self.history_id:
            try:
                counts.append(self.checkpoint_manager.get_processed_rows(self.history_id))
            except Exception as e:
                self.add_log(f"진행량 집계 실패, 이번 실행분만 기록합니다: {e}", "WARNING")

        if self.worker and hasattr(self.worker, "get_stats"):
            try:
                counts.append(int(self.worker.get_stats().get("total_rows") or 0))
            except Exception:
                pass

        return max(counts, default=0)

    def add_log(self, message: str, level: str = "INFO") -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        # 메시지에 <, & 같은 문자가 있어도 그대로 보이도록 이스케이프한다.
        safe = html.escape(message).replace("\n", "<br>")
        color = log_color(level)
        self.log_text.append(
            f'<span style="color:{TEXT_MUTED}">[{timestamp}]</span> '
            f'<span style="color:{color}">{level:<7} {safe}</span>'
        )
        self.log_text.moveCursor(QTextCursor.MoveOperation.End)
        log_emitter.emit_log(level, message)

    # ── 닫기 ───────────────────────────────────────────────
    def _block_close_while_running(self) -> bool:
        if not self._is_running():
            return False
        QMessageBox.warning(self, "진행 중", self.CLOSE_BLOCKED_TEXT)
        return True

    def reject(self) -> None:
        # Esc 키는 closeEvent를 거치지 않을 수 있으므로 여기서도 막는다.
        if self._block_close_while_running():
            return
        if not self._prepare_close():
            QTimer.singleShot(self.SCAN_SHUTDOWN_STEP_MS, self.reject)
            return
        super().reject()

    def closeEvent(self, event) -> None:
        if self._block_close_while_running():
            event.ignore()
            return
        # 조회 워커는 닫기를 막지 않지만, 정리하지 않고 닫으면 실행 중인
        # QThread가 파괴돼 프로세스가 죽는다(main_window가 deleteLater를 건다).
        if not self._prepare_close():
            event.ignore()
            QTimer.singleShot(self.SCAN_SHUTDOWN_STEP_MS, self.close)
            return
        event.accept()
