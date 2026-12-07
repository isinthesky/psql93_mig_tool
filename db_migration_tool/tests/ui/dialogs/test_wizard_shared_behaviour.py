"""두 마법사가 똑같이 지켜야 하는 동작.

DB 마법사와 파일 아카이브 마법사는 3단계 창의 뼈대(이동·닫기·로그·파티션 목록·범위 규칙)를
공유한다. 같은 테스트를 두 창(아카이브는 내보내기·가져오기 방향 모두)에 돌려, 공용 코드가
한 창에서만 맞게 동작하는 일을 막는다.

닫기와 조회 슬롯은 메서드를 직접 부르지 않고 Qt를 거쳐 들어간다(Esc 키, 창 닫기, 실제 시그널).
직접 호출은 가상 함수 재정의와 `sender()`가 살아 있는지를 확인하지 못한다.
"""

from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

import src.ui.dialogs.file_archive_migration_dialog as archive_mod
import src.ui.dialogs.migration_wizard_dialog as wizard_mod
from src.core.table_types import TABLE_TYPE_CONFIG, TableType

KINDS = ["wizard", "archive_export", "archive_import"]

CLOSE_BLOCKED = {
    "wizard": "마이그레이션 진행 중에는 닫을 수 없습니다.\n먼저 '작업 취소'로 작업을 멈추세요.",
    "archive_export": "작업 진행 중에는 닫을 수 없습니다.\n먼저 '작업 취소'로 작업을 멈추세요.",
    "archive_import": "작업 진행 중에는 닫을 수 없습니다.\n먼저 '작업 취소'로 작업을 멈추세요.",
}
LAMP_TITLES = {
    "wizard": ("소스 DB:", "대상 DB:"),
    "archive_export": ("소스 DB:", "대상 Archive:"),
    "archive_import": ("소스 Archive:", "대상 DB:"),
}


def _build(kind: str):
    profile = MagicMock()
    profile.id = 1
    profile.name = "공통 동작 프로필"

    if kind == "wizard":
        profile.source_config = {}
        profile.target_config = {}
        module, cls = wizard_mod, wizard_mod.MigrationWizardDialog
    else:
        export = kind == "archive_export"
        profile.migration_mode = "postgres_to_file" if export else "file_to_postgres"
        profile.source_kind = "postgres" if export else "file"
        profile.target_kind = "file" if export else "postgres"
        profile.source_config = {} if export else {"archive_path": "D:/archive"}
        profile.target_config = {"archive_path": "D:/archive"} if export else {}
        module, cls = archive_mod, archive_mod.FileArchiveMigrationDialog

    with (
        patch.object(module, "HistoryManager") as history_manager,
        patch.object(module, "CheckpointManager"),
        patch.object(cls, "check_connections", lambda self: None),
    ):
        history_manager.return_value.get_incomplete_history.return_value = None
        return cls(None, profile)


def _settle(dlg) -> None:
    """테스트가 남긴 실행 상태를 치운다(pytest-qt가 창을 닫기 직전에 부른다).

    '실행 중'으로 남아 있으면 닫기 가드가 실제 경고 창을 띄우고, 그 창을 눌러 줄 사람이
    없어 테스트가 멈춘다. 픽스처의 정리 구간은 pytest-qt가 창을 닫은 뒤에 돌아 너무 늦다.
    """
    dlg.worker = None
    dlg._set_run_state("idle")


def _open(qtbot, kind: str):
    dlg = _build(kind)
    dlg.kind = kind
    qtbot.addWidget(dlg, before_close_func=_settle)
    return dlg


@pytest.fixture(params=KINDS)
def dialog(request, qtbot):
    return _open(qtbot, request.param)


def _fill(dlg, count: int = 4) -> None:
    module = wizard_mod if dlg.kind == "wizard" else archive_mod
    dlg.discovered_partitions = [
        module.PartitionSummary(f"tbl_{i}", i * 1000, TableType.POINT_HISTORY) for i in range(count)
    ]
    dlg._render_partition_list()


def _check_states(dlg) -> dict[str, bool]:
    states = {}
    for i in range(dlg.partition_list.count()):
        item = dlg.partition_list.item(i)
        name = item.data(Qt.ItemDataRole.UserRole)
        if name:
            states[name] = item.checkState() == Qt.CheckState.Checked
    return states


class TestClosingThroughQt:
    """닫기는 Qt가 부르는 가상 함수(reject, closeEvent)로 들어온다."""

    def test_escape_is_refused_while_running(self, dialog):
        dialog.show()
        dialog._set_run_state("running")

        with patch.object(QMessageBox, "warning") as warning:
            QTest.keyClick(dialog, Qt.Key.Key_Escape)

        assert dialog.isVisible()
        warning.assert_called_once()
        assert warning.call_args.args[1:] == ("진행 중", CLOSE_BLOCKED[dialog.kind])

    def test_window_close_is_refused_while_running(self, dialog):
        dialog.show()
        dialog._set_run_state("running")

        with patch.object(QMessageBox, "warning") as warning:
            closed = dialog.close()

        assert closed is False
        assert dialog.isVisible()
        warning.assert_called_once()

    def test_escape_closes_an_idle_dialog(self, dialog):
        dialog.show()

        with patch.object(QMessageBox, "warning") as warning:
            QTest.keyClick(dialog, Qt.Key.Key_Escape)

        assert not dialog.isVisible()
        warning.assert_not_called()

    def test_window_close_closes_an_idle_dialog(self, dialog):
        dialog.show()

        assert dialog.close() is True
        assert not dialog.isVisible()

    def test_close_button_goes_through_the_same_guard(self, dialog):
        dialog.show()
        dialog._set_run_state("running")
        # 실행 중에는 닫기 버튼이 꺼져 있다. 켜져 있었다 해도 막혀야 한다.
        dialog.close_btn.setEnabled(True)

        with patch.object(QMessageBox, "warning") as warning:
            dialog.close_btn.click()

        assert dialog.isVisible()
        warning.assert_called_once()

    @pytest.mark.parametrize("entry", ["close", "escape"])
    def test_closing_waits_for_scans_that_have_not_stopped(self, dialog, entry):
        """조회 워커가 아직 멈추지 않았으면 닫지 않고 잠시 뒤 다시 시도한다.

        실행 중인 QThread를 정리하지 않고 닫으면 프로세스가 죽는다.
        """
        dialog.show()

        with (
            patch.object(dialog, "_prepare_close", return_value=False),
            patch.object(QTimer, "singleShot") as retry,
        ):
            if entry == "close":
                dialog.close()
            else:
                QTest.keyClick(dialog, Qt.Key.Key_Escape)

        assert dialog.isVisible()
        retry.assert_called_once()
        delay, callback = retry.call_args.args
        assert delay == dialog.SCAN_SHUTDOWN_STEP_MS
        assert callback.__name__ == ("close" if entry == "close" else "reject")
        assert callback.__self__ is dialog


class _Emitter(QObject):
    """조회 워커 자리에 서는 발신자. 슬롯은 `sender().generation`을 읽는다."""

    finished = Signal()
    progress = Signal(int, int, int)

    def __init__(self, generation: int):
        super().__init__()
        self.generation = generation


class TestScanSlotsThroughSignals:
    """탐색 슬롯은 실제 시그널로 불려야 `sender()`가 발신자를 가리킨다."""

    def test_finished_from_the_current_scan_clears_the_busy_text(self, dialog):
        emitter = _Emitter(dialog._scan_gen)
        emitter.finished.connect(dialog._on_discovery_finished)
        dialog._mark_scan_started("discover")
        dialog.discover_status.setText("파티션 탐색 중...")

        emitter.finished.emit()

        assert not dialog._is_scan_inflight("discover")
        assert dialog.discover_status.text() == "파티션 탐색이 중단되었습니다"

    def test_finished_from_a_stale_scan_leaves_the_text_alone(self, dialog):
        """세대가 지난 탐색의 종료 신호는 지금 화면의 문구를 건드리지 않는다."""
        emitter = _Emitter(dialog._scan_gen - 1)
        emitter.finished.connect(dialog._on_discovery_finished)
        dialog._mark_scan_started("discover")
        dialog.discover_status.setText("파티션 탐색 중...")

        emitter.finished.emit()

        assert not dialog._is_scan_inflight("discover")
        assert dialog.discover_status.text() == "파티션 탐색 중..."

    def test_progress_is_shown_only_for_the_current_scan(self, dialog):
        emitter = _Emitter(dialog._scan_gen)
        emitter.progress.connect(dialog._on_discovery_progress)

        emitter.progress.emit(dialog._scan_gen, 3, 10)
        assert dialog.discover_status.text() == "파티션 탐색 중... (3/10)"

        emitter.progress.emit(dialog._scan_gen - 1, 9, 10)
        assert dialog.discover_status.text() == "파티션 탐색 중... (3/10)"

    def test_scan_buttons_follow_what_is_in_flight(self, dialog):
        _fill(dialog)
        dialog._sync_scan_buttons()
        assert dialog.discover_btn.isEnabled()
        assert dialog.check_completed_btn.isEnabled()

        dialog._mark_scan_started("target")
        dialog._sync_scan_buttons()
        assert not dialog.discover_btn.isEnabled()
        assert not dialog.check_completed_btn.isEnabled()

        dialog._mark_scan_finished("target")
        dialog.discovered_partitions = []
        dialog._sync_scan_buttons()
        assert dialog.discover_btn.isEnabled()
        assert not dialog.check_completed_btn.isEnabled(), "찾은 파티션이 없으면 확인할 것이 없다"

    def test_changing_a_scan_condition_starts_a_new_generation(self, dialog):
        before = dialog._scan_gen

        dialog._on_scan_condition_changed()

        assert dialog._scan_gen == before + 1


class TestPartitionList:
    def test_everything_found_is_selected_by_default(self, dialog):
        _fill(dialog)

        assert dialog.get_selected_partition_names() == ["tbl_0", "tbl_1", "tbl_2", "tbl_3"]
        assert dialog.partition_count_label.text() == "총 4개"
        assert dialog.partition_selected_label.text() == "선택 4개"
        assert dialog.partition_rows_label.text() == "선택 6,000 rows"

    def test_filter_hides_rows_without_changing_the_selection(self, dialog):
        _fill(dialog)

        dialog._apply_partition_filter("TBL_1 ")

        hidden = [dialog.partition_list.item(i).isHidden() for i in range(4)]
        assert hidden == [True, False, True, True]
        assert dialog.partition_count_label.text() == "표시 1개 / 총 4개"
        # 걸러져 안 보여도 체크된 항목은 실행 대상이다.
        assert dialog.get_selected_partition_names() == ["tbl_0", "tbl_1", "tbl_2", "tbl_3"]
        assert dialog.partition_selected_label.text() == "선택 4개 (필터 밖 3개 포함)"
        assert dialog.partition_selected_label.toolTip() != ""

    def test_bulk_actions_touch_only_what_is_visible(self, dialog):
        _fill(dialog)
        dialog._apply_partition_filter("tbl_1")

        dialog._bulk_check(False)

        assert _check_states(dialog) == {
            "tbl_0": True,
            "tbl_1": False,
            "tbl_2": True,
            "tbl_3": True,
        }

        dialog._apply_partition_filter("")
        dialog._bulk_check(True)
        assert all(_check_states(dialog).values())
        assert dialog.partition_selected_label.toolTip() == ""

    def test_selecting_the_unfinished_skips_partitions_the_target_already_has(self, dialog):
        _fill(dialog)
        dialog._bulk_check(False)
        dialog._target_has_data = {"tbl_2": True}

        dialog._select_excluding_completed()

        assert _check_states(dialog) == {
            "tbl_0": True,
            "tbl_1": True,
            "tbl_2": False,
            "tbl_3": True,
        }

    def test_estimated_rows_make_the_total_an_estimate(self, dialog):
        _fill(dialog)
        dialog.discovered_partitions[1].row_count_estimated = True

        dialog._update_counts()

        assert dialog.partition_rows_label.text() == "선택 약 6,000 rows"

    def test_rendering_does_not_fire_a_change_per_row(self, dialog):
        """그리는 동안 itemChanged를 막지 않으면 항목 수의 제곱만큼 갱신이 돈다."""
        changes = []
        dialog.partition_list.itemChanged.connect(lambda _item: changes.append(1))

        _fill(dialog, count=50)

        assert changes == []
        assert not dialog.partition_list.signalsBlocked()


class TestWizardOnlyCompletion:
    def test_wizard_also_skips_what_an_earlier_run_completed(self, qtbot):
        """'완료'의 뜻은 창마다 다르다. DB 마법사만 이전 작업의 완료 기록을 함께 본다."""
        dlg = _open(qtbot, "wizard")
        _fill(dlg)
        dlg._completed_from_history = {"tbl_3"}
        dlg._target_has_data = {"tbl_2": True}

        dlg._select_excluding_completed()

        assert _check_states(dlg) == {
            "tbl_0": True,
            "tbl_1": True,
            "tbl_2": False,
            "tbl_3": False,
        }


class TestScopeRules:
    @pytest.mark.parametrize(
        ("days", "yesterday", "start_offset", "end_offset"),
        [(0, False, 0, 0), (1, True, 1, 1), (7, False, 6, 0), (30, False, 29, 0)],
        ids=["오늘", "어제", "최근 7일", "최근 30일"],
    )
    def test_date_presets(self, dialog, days, yesterday, start_offset, end_offset):
        today = date.today()

        dialog._set_preset_days(days, yesterday)

        assert dialog.start_date_edit.date().toPython() == today - timedelta(days=start_offset)
        assert dialog.end_date_edit.date().toPython() == today - timedelta(days=end_offset)

    def test_the_last_checked_item_cannot_be_unchecked(self, dialog):
        boxes = dialog.table_type_checkboxes
        only = boxes[TableType.POINT_HISTORY]

        assert only.isChecked() and not only.isEnabled()
        assert only.toolTip() == "최소 1개 항목은 선택되어 있어야 합니다."

        other_type = next(t for t in boxes if t is not TableType.POINT_HISTORY)
        boxes[other_type].setChecked(True)

        assert only.isEnabled()
        assert boxes[other_type].isEnabled()

    def test_item_tooltips(self, dialog):
        """잠기지 않은 항목의 설명. 창마다 글이 다르다."""
        for table_type, box in dialog.table_type_checkboxes.items():
            if not box.isEnabled():
                continue
            config = TABLE_TYPE_CONFIG[table_type]
            expected = (
                config.description
                if dialog.kind == "wizard"
                else f"{config.display_name} 파티션을 대상에 포함합니다."
            )
            assert box.toolTip() == expected

    def test_error_strategy_follows_the_radio(self, dialog):
        assert dialog.error_strategy == "stop"

        dialog.skip_on_error_radio.setChecked(True)
        assert dialog.error_strategy == "skip"

        dialog.stop_on_error_radio.setChecked(True)
        assert dialog.error_strategy == "stop"


class TestShell:
    def test_connection_lamps_name_both_ends(self, dialog):
        titles = (dialog.source_lamp.title_label.text(), dialog.target_lamp.title_label.text())

        assert titles == LAMP_TITLES[dialog.kind]

    def test_back_moves_one_page_and_stops_at_the_first(self, dialog):
        dialog.pages.setCurrentIndex(1)

        dialog.go_back()
        assert dialog.pages.currentIndex() == 0

        dialog.go_back()
        assert dialog.pages.currentIndex() == 0

    def test_log_lines_are_escaped(self, dialog):
        dialog.add_log("<b>굵게</b> & 줄\n바꿈", "ERROR")

        text = dialog.log_text.toPlainText()
        assert "<b>굵게</b> & 줄" in text
        assert "ERROR" in text
        assert "바꿈" in text.splitlines()[-1]

    def test_running_is_reported_from_the_run_state(self, dialog):
        assert dialog._is_running() is False

        dialog._set_run_state("running")
        assert dialog._is_running() is True

        dialog._set_run_state("stopped")
        assert dialog._is_running() is False

    def test_a_live_worker_counts_as_running_whatever_the_state_says(self, dialog):
        dialog.worker = MagicMock(is_running=True)

        assert dialog._is_running() is True

    def test_processed_rows_take_the_larger_of_checkpoints_and_worker(self, dialog):
        dialog.history_id = 7
        dialog.checkpoint_manager.get_processed_rows.return_value = 500
        dialog.worker = MagicMock()
        dialog.worker.get_stats.return_value = {"total_rows": 120}

        assert dialog._get_processed_rows() == 500

        dialog.worker.get_stats.return_value = {"total_rows": 900}
        assert dialog._get_processed_rows() == 900

    def test_processed_rows_survive_a_failed_checkpoint_read(self, dialog):
        dialog.history_id = 7
        dialog.checkpoint_manager.get_processed_rows.side_effect = RuntimeError("db locked")
        dialog.worker = MagicMock()
        dialog.worker.get_stats.return_value = {"total_rows": 120}

        assert dialog._get_processed_rows() == 120
        assert "진행량 집계 실패" in dialog.log_text.toPlainText()

    def test_processed_rows_are_zero_with_nothing_to_read(self, dialog):
        dialog.history_id = None
        dialog.worker = None

        assert dialog._get_processed_rows() == 0


class TestWizardPause:
    def test_a_paused_wizard_still_counts_as_running(self, qtbot):
        """일시정지는 DB 마법사에만 있다. 멈춰 있어도 닫을 수 없다."""
        dlg = _open(qtbot, "wizard")

        dlg._set_run_state("paused")

        assert dlg._is_running() is True
