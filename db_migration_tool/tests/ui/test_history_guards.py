"""이력 무결성 가드의 UI 경로 — H-08, H-09, M-12.

모델 계층 테스트(tests/models/test_history_*.py)가 규칙을 보고, 여기서는
다이얼로그와 메인 창이 그 규칙을 실제로 거치는지 본다.
"""

from __future__ import annotations

import copy
import os
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QMessageBox
from sqlalchemy import text

import src.database.local_db as local_db_module
import src.ui.dialogs.file_archive_migration_dialog as archive_mod
import src.ui.dialogs.migration_wizard_dialog as wizard_mod
import src.ui.dialogs.resume_guard as resume_guard
from src.database.local_db import Checkpoint, MigrationHistory
from src.models.history import CheckpointManager, HistoryManager
from src.models.profile import ConnectionProfile
from src.ui.main_window import MainWindow

PLAN = ["point_history_260101", "point_history_260102", "point_history_260103"]
SRC = {"host": "s.example", "port": 5446, "database": "bms93", "username": "u", "password": "a"}
DST = {"host": "d.example", "port": 5445, "database": "bms30", "username": "u", "password": "a"}
YES = QMessageBox.StandardButton.Yes
NO = QMessageBox.StandardButton.No


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / "ui-history.db")
    instance = local_db_module.LocalDatabase()
    instance.db_path = path
    instance.initialize()
    monkeypatch.setattr(local_db_module, "_db_instance", instance, raising=False)
    yield instance
    if instance.engine:
        instance.engine.dispose()
    if os.path.exists(path):
        os.remove(path)


def _profile(src=None, dst=None) -> ConnectionProfile:
    return ConnectionProfile(
        id=1,
        name="p",
        source_config=copy.deepcopy(src or SRC),
        target_config=copy.deepcopy(dst or DST),
    )


def _wizard(qtbot, profile) -> wizard_mod.MigrationWizardDialog:
    with patch.object(wizard_mod.MigrationWizardDialog, "check_connections", lambda self: None):
        dlg = wizard_mod.MigrationWizardDialog(None, profile)
    qtbot.addWidget(dlg)
    return dlg


def _settle(dlg) -> None:
    """워커는 목(mock)이라 끝나지 않는다. 실행 상태를 내려야 정리 때 '진행 중' 경고 창이 안 뜬다."""
    dlg.worker = None
    dlg._set_run_state("idle")


def _counts(db) -> tuple[int, int]:
    with db.session_scope() as s:
        return s.query(MigrationHistory).count(), s.query(Checkpoint).count()


def _choose(types):
    """legacy 채택 때 '원래 작업의 항목'을 고르는 창의 답(None = 취소)."""
    return patch.object(
        resume_guard,
        "choose_original_types",
        return_value=None if types is None else list(types),
    )


def _legacy_history(names=PLAN, start="2026-01-01", end="2026-01-03") -> int:
    """구버전 경로(create_history + checkpoint 개별 생성)로 만든 legacy 이력."""
    hm, cm = HistoryManager(), CheckpointManager()
    legacy = hm.create_history(1, start, end)
    assert legacy.id is not None
    for name in names:
        cm.create_checkpoint(legacy.id, name)
    return legacy.id


# ---------------------------------------------------------------- H-09


class TestWizardCreatesPlanAtomically:
    def test_checkpoint_failure_leaves_no_orphan_history(self, qtbot, db):
        with db.engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TRIGGER inject_fail BEFORE INSERT ON checkpoints "
                    f"WHEN NEW.partition_name = '{PLAN[2]}' "
                    "BEGIN SELECT RAISE(ABORT, 'injected'); END"
                )
            )
        dlg = _wizard(qtbot, _profile())
        dlg.source_connected = dlg.target_connected = True
        dlg._frozen_selection = list(PLAN)

        with (
            patch.object(wizard_mod, "CopyMigrationWorker") as worker_cls,
            patch.object(wizard_mod.QMessageBox, "critical") as critical,
        ):
            try:
                dlg.start_migration()
            except Exception:  # 수정 전 코드는 예외가 새어 나간다 — 결과만 본다
                pass
        _settle(dlg)

        assert _counts(db) == (0, 0)
        worker_cls.assert_not_called()
        critical.assert_called_once()
        assert dlg.history_id is None

    def test_success_records_plan_and_all_checkpoints(self, qtbot, db):
        dlg = _wizard(qtbot, _profile())
        dlg.source_connected = dlg.target_connected = True
        dlg._frozen_selection = list(PLAN)

        with patch.object(wizard_mod, "CopyMigrationWorker"):
            dlg.start_migration()
        _settle(dlg)

        assert dlg.history_id is not None
        item = HistoryManager().get_history(dlg.history_id)
        assert item is not None and item.planned_count == len(PLAN)
        assert _counts(db) == (1, len(PLAN))


# ---------------------------------------------------------------- H-08


def _planned_history(profile=None, error_strategy=None) -> int:
    item = HistoryManager().create_planned_history(
        profile or _profile(), PLAN, "2026-01-01", "2026-01-03", error_strategy=error_strategy
    )
    assert item.id is not None
    return item.id


class TestWizardResumeGate:
    def test_changed_target_is_refused(self, qtbot, db):
        _planned_history()
        moved = _profile(SRC, dict(DST, database="temp"))
        dlg = _wizard(qtbot, moved)

        with (
            patch.object(resume_guard.QMessageBox, "warning") as warning,
            patch.object(resume_guard.QMessageBox, "question", return_value=NO),
        ):
            dlg._on_resume_clicked()

        assert dlg.resume_mode is False
        assert dlg.history_id is None
        assert dlg._frozen_selection == []
        warning.assert_called_once()

    def test_password_rotation_resumes(self, qtbot, db):
        hid = _planned_history()
        dlg = _wizard(qtbot, _profile(dict(SRC, password="b"), dict(DST, password="c")))

        dlg._on_resume_clicked()

        assert dlg.resume_mode is True
        assert dlg.history_id == hid
        assert dlg._frozen_selection == PLAN

    def test_refused_history_can_be_explicitly_abandoned(self, qtbot, db):
        hid = _planned_history()
        dlg = _wizard(qtbot, _profile(SRC, dict(DST, database="temp")))

        with (
            patch.object(resume_guard.QMessageBox, "warning"),
            patch.object(resume_guard.QMessageBox, "question", return_value=YES),
        ):
            dlg._on_resume_clicked()

        assert dlg.resume_mode is False
        item = HistoryManager().get_history(hid)
        assert item is not None and item.status == "cancelled"
        assert HistoryManager().get_incomplete_history(1) is None

    def test_legacy_history_requires_confirmation(self, qtbot, db):
        hm, cm = HistoryManager(), CheckpointManager()
        legacy = hm.create_history(1, "2026-01-01", "2026-01-03")
        assert legacy.id is not None
        for name in PLAN:
            cm.create_checkpoint(legacy.id, name)
        dlg = _wizard(qtbot, _profile())

        with (
            _choose(["point_history"]),
            patch.object(resume_guard.QMessageBox, "question", return_value=NO) as question,
        ):
            dlg._on_resume_clicked()

        question.assert_called_once()
        assert dlg.resume_mode is False
        item = hm.get_history(legacy.id)
        assert item is not None and item.plan_version is None

    def test_legacy_history_confirmed_is_adopted(self, qtbot, db):
        hm, cm = HistoryManager(), CheckpointManager()
        legacy = hm.create_history(1, "2026-01-01", "2026-01-03")
        assert legacy.id is not None
        for name in PLAN:
            cm.create_checkpoint(legacy.id, name)
        dlg = _wizard(qtbot, _profile())

        with (
            _choose(["point_history"]),
            patch.object(resume_guard.QMessageBox, "question", return_value=YES),
        ):
            dlg._on_resume_clicked()

        assert dlg.resume_mode is True
        assert dlg._frozen_selection == PLAN
        item = hm.get_history(legacy.id)
        assert item is not None and item.plan_version == 1

    def _truncated_legacy(self) -> int:
        """구버전 H-09로 3일 범위에 checkpoint가 2개만 남은 legacy 이력."""
        hm, cm = HistoryManager(), CheckpointManager()
        legacy = hm.create_history(1, "2026-01-01", "2026-01-03")
        assert legacy.id is not None
        for name in PLAN[:2]:
            cm.create_checkpoint(legacy.id, name)
        return legacy.id

    def test_legacy_gap_is_shown_and_supplemented_on_confirm(self, qtbot, db):
        hid = self._truncated_legacy()
        dlg = _wizard(qtbot, _profile())

        with (
            _choose(["point_history"]),
            patch.object(resume_guard.QMessageBox, "question", return_value=YES) as question,
        ):
            dlg._on_resume_clicked()

        question.assert_called_once()
        shown = question.call_args.args[2]
        # 범위 대비 누락을 수치와 이름으로 보여 주고, 보충된다고 알린다.
        assert "누락 1개" in shown
        assert PLAN[2] in shown
        assert "보충" in shown
        # 남은 2개만이 아니라 범위 전체(3개)가 계획·재개 대상이 된다.
        assert dlg.resume_mode is True
        assert dlg._frozen_selection == PLAN
        item = HistoryManager().get_history(hid)
        assert item is not None and item.planned_count == 3

    def test_legacy_gap_declined_writes_nothing(self, qtbot, db):
        hid = self._truncated_legacy()
        dlg = _wizard(qtbot, _profile())

        with (
            _choose(["point_history"]),
            patch.object(resume_guard.QMessageBox, "question", return_value=NO),
        ):
            dlg._on_resume_clicked()

        assert dlg.resume_mode is False
        item = HistoryManager().get_history(hid)
        assert item is not None and item.plan_version is None
        assert _counts(db) == (1, 2)

    def test_legacy_with_unreadable_range_is_not_adopted(self, qtbot, db):
        """범위를 모르면 누락을 확인할 수 없으므로 채택 확인 대신 거부·폐기 안내로 간다."""
        hm, cm = HistoryManager(), CheckpointManager()
        legacy = hm.create_history(1, "", "")
        assert legacy.id is not None
        cm.create_checkpoint(legacy.id, PLAN[0])
        dlg = _wizard(qtbot, _profile())

        with (
            patch.object(resume_guard.QMessageBox, "warning") as warning,
            patch.object(resume_guard.QMessageBox, "question", return_value=NO) as question,
        ):
            dlg._on_resume_clicked()

        warning.assert_called_once()
        assert "범위" in warning.call_args.args[2]
        # 묻는 것은 폐기 여부 하나뿐이다(채택 확인 없음).
        question.assert_called_once()
        assert question.call_args.args[1] == "미완료 작업 폐기"
        assert dlg.resume_mode is False
        item = hm.get_history(legacy.id)
        assert item is not None and item.plan_version is None

    def test_restart_after_stop_revalidates_plan(self, qtbot, db):
        """같은 창에서 중단 후 '다시 시작'도 계획 기준 pending을 쓴다."""
        hid = _planned_history()
        with db.session_scope() as s:
            s.query(Checkpoint).filter(Checkpoint.partition_name == PLAN[1]).delete()
        dlg = _wizard(qtbot, _profile())
        dlg.source_connected = dlg.target_connected = True
        dlg.history_id = hid

        with patch.object(wizard_mod, "CopyMigrationWorker") as worker_cls:
            dlg.start_migration()
        _settle(dlg)

        assert dlg.resume_mode is True
        assert worker_cls.call_args.args[1] == PLAN


PS = ["point_sec_history_260101", "point_sec_history_260102", "point_sec_history_260103"]
MONTHLY_TRAILING = ["running_time_history_2601", "trend_history_2601"]


class TestLegacyMultiTypeAdoption:
    """리뷰 major(H-08): 다중 유형 legacy 이력이 유형 경계에서 끊기면 뒤 유형이 통째로 없다.

    PH checkpoint만 남은 이력은 'PH만 고른 작업'과 'PH 뒤에서 끊긴 PH+PS(+RT/TH) 작업'을
    로컬 데이터로 구분할 수 없다. 뒤 유형(PS·RT·TH)의 포함 여부를 사용자가 유형마다 명시적으로
    고른다 — **기본값이 없다**(리뷰 라운드 1: 기본 포함은 가장 흔한 PH 단일 유형 이력을 뒤 유형
    보충, import에서는 대상 TRUNCATE로 바꾼다). ED는 생성 순서상 PH보다 앞이라 원래 선택하지
    않은 것이 확실하다. 이력이 시작된 날에 없던 유형도 묻지 않는다.
    """

    def test_trailing_types_chosen_to_include_are_supplemented(self, qtbot, db):
        hid = _legacy_history()
        dlg = _wizard(qtbot, _profile())

        with (
            _choose(
                ["point_history", "point_sec_history", "running_time_history", "trend_history"]
            ),
            patch.object(resume_guard.QMessageBox, "question", return_value=YES) as question,
        ):
            dlg._on_resume_clicked()

        shown = question.call_args.args[2]
        assert "point_sec_history" in shown
        assert "energy_display" not in shown
        # 끊겨서 빠졌을 수 있는 뒤 유형까지 계획·재개 대상이 된다(subset 완료 방지).
        expected = sorted([*PLAN, *PS, *MONTHLY_TRAILING])
        assert dlg.resume_mode is True
        assert dlg._frozen_selection == expected
        item = HistoryManager().get_history(hid)
        assert item is not None and item.planned_count == len(expected)

    def test_accepting_the_chooser_without_deciding_writes_nothing(self, qtbot, db):
        """'확인'만 눌러서는 어떤 유형도 포함·제외되지 않는다(기본값 없음, fail-closed)."""
        hid = _legacy_history()
        dlg = _wizard(qtbot, _profile())

        with (
            patch.object(
                resume_guard.LegacyTypeChooser,
                "exec",
                return_value=resume_guard.QDialog.DialogCode.Accepted,
            ),
            patch.object(resume_guard.QMessageBox, "question", return_value=YES) as question,
        ):
            dlg._on_resume_clicked()

        question.assert_not_called()
        assert dlg.resume_mode is False
        item = HistoryManager().get_history(hid)
        assert item is not None and item.plan_version is None
        assert _counts(db) == (1, 3)

    def test_unselected_types_are_not_in_the_warning(self, qtbot, db):
        _legacy_history()
        dlg = _wizard(qtbot, _profile())

        with (
            _choose(["point_history", "point_sec_history"]),
            patch.object(resume_guard.QMessageBox, "question", return_value=YES) as question,
        ):
            dlg._on_resume_clicked()

        shown = question.call_args.args[2]
        assert "누락 3개" in shown
        assert "point_sec_history" in shown
        for unselected in ("running_time_history", "trend_history", "energy_display"):
            assert unselected not in shown
        assert dlg._frozen_selection == sorted([*PLAN, *PS])

    def test_cancelled_type_choice_writes_nothing(self, qtbot, db):
        hid = _legacy_history()
        dlg = _wizard(qtbot, _profile())

        with (
            _choose(None),
            patch.object(resume_guard.QMessageBox, "question", return_value=YES) as question,
        ):
            dlg._on_resume_clicked()

        question.assert_not_called()
        assert dlg.resume_mode is False
        item = HistoryManager().get_history(hid)
        assert item is not None and item.plan_version is None
        assert _counts(db) == (1, 3)

    def test_chooser_has_no_default_and_requires_every_decision(self, qtbot, db):
        hid = _legacy_history()
        coverage = HistoryManager().prepare_resume(hid, _profile()).legacy
        assert coverage is not None

        chooser = resume_guard.LegacyTypeChooser(None, coverage, "postgres_to_postgres")
        qtbot.addWidget(chooser)

        # checkpoint가 있는 유형은 고를 대상이 아니다(항상 포함). 앞 유형(ED)은 보이지 않는다.
        assert sorted(chooser.choices) == [
            "point_sec_history",
            "running_time_history",
            "trend_history",
        ]
        assert not any(
            include.isChecked() or exclude.isChecked()
            for include, exclude in chooser.choices.values()
        )
        assert not chooser.ok_button.isEnabled()
        assert chooser.chosen_types() is None

        chooser.choices["point_sec_history"][0].setChecked(True)
        chooser.choices["running_time_history"][1].setChecked(True)
        assert not chooser.ok_button.isEnabled()
        assert chooser.chosen_types() is None

        chooser.choices["trend_history"][1].setChecked(True)
        assert chooser.ok_button.isEnabled()
        assert chooser.chosen_types() == ["point_history", "point_sec_history"]

    def test_import_chooser_says_including_empties_target_partitions(self, qtbot, db):
        hid = _legacy_history()
        coverage = HistoryManager().prepare_resume(hid, _profile()).legacy
        assert coverage is not None

        chooser = resume_guard.LegacyTypeChooser(None, coverage, "file_to_postgres")
        qtbot.addWidget(chooser)

        assert "비운 뒤" in chooser.intro.text()

    def test_types_that_did_not_exist_yet_are_not_asked(self, qtbot, db):
        """다중 유형 지원(2025-11-19) 전에 시작한 이력은 PH 단일 유형이 확실하다."""
        hid = _legacy_history()
        with db.session_scope() as s:
            s.query(MigrationHistory).filter(MigrationHistory.id == hid).update(
                {"started_at": datetime(2025, 11, 1, 10, 0)}
            )
        dlg = _wizard(qtbot, _profile())

        with (
            patch.object(resume_guard, "choose_original_types") as chooser,
            patch.object(resume_guard.QMessageBox, "question", return_value=YES),
        ):
            dlg._on_resume_clicked()

        chooser.assert_not_called()
        assert dlg.resume_mode is True
        assert dlg._frozen_selection == PLAN


class TestArchiveResumeGate:
    def _dialog(self, qtbot, profile) -> archive_mod.FileArchiveMigrationDialog:
        with patch.object(
            archive_mod.FileArchiveMigrationDialog, "check_connections", lambda self: None
        ):
            dlg = archive_mod.FileArchiveMigrationDialog(None, profile)
        qtbot.addWidget(dlg)
        return dlg

    def test_changed_archive_path_is_refused(self, qtbot, db, tmp_path):
        original = _profile(SRC, {"kind": "file", "archive_path": str(tmp_path / "a")})
        _planned_history(original)
        moved = _profile(SRC, {"kind": "file", "archive_path": str(tmp_path / "b")})
        dlg = self._dialog(qtbot, moved)

        with (
            patch.object(resume_guard.QMessageBox, "warning") as warning,
            patch.object(resume_guard.QMessageBox, "question", return_value=NO),
        ):
            dlg._on_resume_clicked()

        assert dlg.resume_mode is False
        warning.assert_called_once()

    def test_same_archive_resumes(self, qtbot, db, tmp_path):
        original = _profile(SRC, {"kind": "file", "archive_path": str(tmp_path / "a")})
        hid = _planned_history(original)
        dlg = self._dialog(
            qtbot, _profile(SRC, {"kind": "file", "archive_path": str(tmp_path / "a")})
        )

        dlg._on_resume_clicked()

        assert dlg.resume_mode is True
        assert dlg.history_id == hid
        assert dlg._frozen_selection == PLAN

    def _start(self, dlg):
        security = MagicMock(passphrase=None, allow_legacy_unverified=False)
        with (
            patch.object(archive_mod, "prompt_archive_security", return_value=security),
            patch.object(archive_mod, "PostgresToFileArchiveWorker") as worker_cls,
        ):
            dlg.start_migration()
        _settle(dlg)
        return worker_cls

    def test_adopted_legacy_archive_run_tolerates_only_supplemented_partitions(
        self, qtbot, db, tmp_path
    ):
        """H-09 리뷰: 보충한 '있을 수 있는 이름'만 원본에 없어도 0건 완료로 닫는다.

        리뷰 라운드 1: 원래 checkpoint(PLAN[:2])는 구버전이 실제로 고른 파티션이라, 없어졌다면
        잘못된 원본·아카이브를 가리킨다 — 워커에 '없어도 되는 이름'으로 넘기지 않는다.
        """
        archive = {"kind": "file", "archive_path": str(tmp_path / "a")}
        _legacy_history(PLAN[:2])
        dlg = self._dialog(qtbot, _profile(SRC, archive))

        with (
            _choose(["point_history"]),
            patch.object(resume_guard.QMessageBox, "question", return_value=YES),
        ):
            dlg._on_resume_clicked()
        assert dlg.resume_mode is True
        worker_cls = self._start(dlg)

        worker_cls.assert_called_once()
        assert worker_cls.call_args.args[1] == PLAN
        assert worker_cls.return_value.absent_ok_partitions == frozenset({PLAN[2]})

    def test_adopted_legacy_without_gaps_tolerates_nothing(self, qtbot, db, tmp_path):
        archive = {"kind": "file", "archive_path": str(tmp_path / "a")}
        _legacy_history()
        dlg = self._dialog(qtbot, _profile(SRC, archive))

        with (
            _choose(["point_history"]),
            patch.object(resume_guard.QMessageBox, "question", return_value=YES),
        ):
            dlg._on_resume_clicked()
        worker_cls = self._start(dlg)

        assert worker_cls.return_value.absent_ok_partitions == frozenset()

    def test_planned_archive_run_keeps_absent_partitions_failing(self, qtbot, db, tmp_path):
        archive = {"kind": "file", "archive_path": str(tmp_path / "a")}
        _planned_history(_profile(SRC, archive))
        dlg = self._dialog(qtbot, _profile(SRC, archive))

        dlg._on_resume_clicked()
        worker_cls = self._start(dlg)

        worker_cls.assert_called_once()
        assert worker_cls.return_value.absent_ok_partitions == frozenset()


# ---------------------------------------------------------------- 재개 잠금


def _archive_profile(tmp_path) -> ConnectionProfile:
    return _profile(SRC, {"kind": "file", "archive_path": str(tmp_path / "a")})


def _archive(qtbot, profile) -> archive_mod.FileArchiveMigrationDialog:
    with patch.object(
        archive_mod.FileArchiveMigrationDialog, "check_connections", lambda self: None
    ):
        dlg = archive_mod.FileArchiveMigrationDialog(None, profile)
    qtbot.addWidget(dlg)
    return dlg


def _archive_import_profile(tmp_path) -> ConnectionProfile:
    return _profile({"kind": "file", "archive_path": str(tmp_path / "a")}, DST)


@pytest.fixture(params=["wizard", "archive", "archive_import"])
def resumable(request, qtbot, db, tmp_path):
    """미완료 이력이 있는 프로필로 연 마법사(DB, 아카이브 내보내기·가져오기)."""
    if request.param == "wizard":
        profile = _profile()
        _planned_history(profile)
        return _wizard(qtbot, profile)
    profile = (
        _archive_profile(tmp_path)
        if request.param == "archive"
        else _archive_import_profile(tmp_path)
    )
    _planned_history(profile)
    return _archive(qtbot, profile)


def _scope_widgets(dlg) -> list:
    """범위 페이지에서 실행 대상·방식을 바꿀 수 있는 위젯(두 마법사 공통)."""
    return [
        *dlg.table_type_checkboxes.values(),
        dlg.stop_on_error_radio,
        dlg.skip_on_error_radio,
        dlg.start_date_edit,
        dlg.end_date_edit,
        dlg.discover_btn,
        dlg.check_completed_btn,
        dlg.select_all_btn,
        dlg.select_none_btn,
        dlg.select_pending_btn,
        # 프리셋은 잠긴 날짜 칸의 값도 바꾼다.
        *dlg.preset_buttons,
    ]


class TestResumeLocksScope:
    """재개의 실행 대상은 원래 계획의 미완료분으로 고정된다.

    범위 페이지를 바꿀 수 있게 두면 바꾼 내용이 실행에 반영되지 않아, 제외했다고 믿은 파티션이
    실행되거나 추가했다고 믿은 파티션이 실행되지 않는다. 두 마법사가 같은 규칙으로 잠근다.
    """

    def test_resume_disables_every_scope_option(self, resumable):
        resumable._on_resume_clicked()

        assert resumable.resume_mode is True
        enabled = [
            w.objectName() or type(w).__name__ for w in _scope_widgets(resumable) if w.isEnabled()
        ]
        assert enabled == []

    def test_lock_survives_the_rules_that_normally_enable_widgets(self, resumable):
        """조회 버튼 규칙과 '마지막 항목' 규칙이 잠금을 풀면 안 된다."""
        resumable._on_resume_clicked()

        resumable._sync_scan_buttons()
        resumable._guard_last_table_type()
        next(iter(resumable.table_type_checkboxes.values())).setChecked(True)

        assert not resumable.discover_btn.isEnabled()
        assert not resumable.check_completed_btn.isEnabled()
        assert not any(cb.isEnabled() for cb in resumable.table_type_checkboxes.values())

    def test_new_run_unlocks_the_scope_again(self, resumable):
        resumable._on_resume_clicked()

        resumable._on_new_run_clicked()

        assert resumable.resume_mode is False
        assert resumable.stop_on_error_radio.isEnabled()
        assert resumable.skip_on_error_radio.isEnabled()
        assert resumable.start_date_edit.isEnabled()
        assert resumable.end_date_edit.isEnabled()
        assert resumable.discover_btn.isEnabled()
        assert resumable.select_all_btn.isEnabled()
        # 하나만 체크돼 있으면 그 항목은 '마지막 하나' 규칙으로 잠기고, 나머지는 켜진다.
        assert any(cb.isEnabled() for cb in resumable.table_type_checkboxes.values())

    def test_new_run_unlocks_the_date_presets(self, resumable):
        resumable._on_resume_clicked()

        resumable._on_new_run_clicked()

        assert len(resumable.preset_buttons) == 4
        assert all(btn.isEnabled() for btn in resumable.preset_buttons)

    @pytest.mark.parametrize("copy_mode_index", [0, 1, 2], ids=["auto", "python", "server"])
    def test_wizard_batch_size_stays_locked_whatever_the_copy_mode_was(
        self, qtbot, db, copy_mode_index
    ):
        """재개는 COPY 모드를 Python으로 강제한다. 그 신호가 배치 크기 잠금을 풀면 안 된다."""
        profile = _profile()
        _planned_history(profile)
        dlg = _wizard(qtbot, profile)
        dlg.copy_mode_combo.setCurrentIndex(copy_mode_index)

        dlg._on_resume_clicked()

        assert dlg.copy_mode == "python"
        assert not dlg.batch_size_spin.isEnabled()
        assert not dlg.copy_mode_combo.isEnabled()

    @pytest.mark.parametrize("copy_mode_index", [0, 1, 2], ids=["auto", "python", "server"])
    def test_wizard_new_run_restores_copy_options(self, qtbot, db, copy_mode_index):
        profile = _profile()
        _planned_history(profile)
        dlg = _wizard(qtbot, profile)
        dlg.copy_mode_combo.setCurrentIndex(copy_mode_index)
        dlg._on_resume_clicked()

        dlg._on_new_run_clicked()

        assert dlg.copy_mode_combo.isEnabled()
        # 재개가 강제한 Python COPY가 그대로 남는다(되돌리지 않는 기존 동작). 배치 크기는 Python에서 쓸 수 있다.
        assert dlg.copy_mode == "python"
        assert dlg.batch_size_spin.isEnabled()

    def test_scan_result_arriving_after_resume_is_discarded(self, resumable):
        """이력과 같은 날짜로 탐색하던 중 재개하면 세대가 바뀌지 않는다. 그래도 결과를 받지 않는다."""
        resumable.start_date_edit.setDate(
            resumable.start_date_edit.date().fromString("2026-01-01", "yyyy-MM-dd")
        )
        resumable.end_date_edit.setDate(
            resumable.end_date_edit.date().fromString("2026-01-03", "yyyy-MM-dd")
        )
        generation = resumable._scan_gen
        resumable._on_resume_clicked()
        assert resumable._scan_gen == generation, (
            "날짜가 같아 세대가 그대로여야 테스트가 의미 있습니다"
        )

        resumable._on_discovery_result(
            generation,
            [
                {
                    "table_name": "point_history_270101",
                    "row_count": 1,
                    "table_type": wizard_mod.TableType.POINT_HISTORY,
                }
            ],
        )

        assert resumable.discovered_partitions == []
        assert resumable.partition_list.count() == 0

    def test_declined_resume_leaves_the_scope_unlocked(self, qtbot, db, tmp_path):
        """재개가 거부되면(연결이 바뀜) 잠그지 않는다."""
        _planned_history(_archive_profile(tmp_path))
        moved = _profile(SRC, {"kind": "file", "archive_path": str(tmp_path / "b")})
        dlg = _archive(qtbot, moved)

        with (
            patch.object(resume_guard.QMessageBox, "warning"),
            patch.object(resume_guard.QMessageBox, "question", return_value=NO),
        ):
            dlg._on_resume_clicked()

        assert dlg.resume_mode is False
        assert dlg.discover_btn.isEnabled()
        assert dlg.start_date_edit.isEnabled()


def _set_recorded_error_strategy(db, value: str | None) -> None:
    with db.session_scope() as s:
        s.query(MigrationHistory).update({"error_strategy": value})


class TestResumeErrorPolicy:
    """재개는 원래 작업의 에러 처리로 돈다. 기록이 없는 옛 이력만 화면 값으로 고정된다."""

    def _start(self, dlg):
        security = MagicMock(passphrase=None, allow_legacy_unverified=False)
        dlg.source_connected = dlg.target_connected = True
        with (
            patch.object(archive_mod, "prompt_archive_security", return_value=security),
            patch.object(archive_mod, "PostgresToFileArchiveWorker") as export_worker,
            patch.object(archive_mod, "FileToPostgresArchiveWorker") as import_worker,
            patch.object(wizard_mod, "CopyMigrationWorker") as copy_worker,
        ):
            dlg.start_migration()
        _settle(dlg)
        started = [w for w in (export_worker, import_worker, copy_worker) if w.called]
        assert len(started) == 1
        started[0].assert_called_once()
        return started[0].return_value

    @pytest.mark.parametrize("recorded", ["skip", "stop"])
    def test_resume_restores_the_recorded_policy(self, resumable, db, recorded):
        """'건너뛰기'로 돌리던 작업을 새 창에서 재개하면 '중단'으로 돌던 문제."""
        _set_recorded_error_strategy(db, recorded)
        resumable._check_incomplete_migration()
        # 화면은 기록과 반대로 둔다 — 되살리는 것이 화면 값이 아니라 기록임을 본다.
        other = (
            resumable.stop_on_error_radio if recorded == "skip" else resumable.skip_on_error_radio
        )
        other.setChecked(True)

        resumable._on_resume_clicked()
        worker = self._start(resumable)

        assert resumable.error_strategy == recorded
        assert resumable.skip_on_error_radio.isChecked() is (recorded == "skip")
        assert not resumable.stop_on_error_radio.isEnabled()
        assert not resumable.skip_on_error_radio.isEnabled()
        assert worker.skip_on_error is (recorded == "skip")

    def test_the_notice_says_which_policy_resume_will_use(self, resumable, db):
        _set_recorded_error_strategy(db, "skip")

        resumable._check_incomplete_migration()

        assert "에러 처리: 건너뛰기" in resumable.incomplete_label.text()

    def test_unknown_recorded_value_is_ignored(self, resumable, db):
        _set_recorded_error_strategy(db, "explode")
        resumable._check_incomplete_migration()

        resumable._on_resume_clicked()
        worker = self._start(resumable)

        assert worker.skip_on_error is False
        assert "에러 처리" not in resumable.incomplete_label.text()

    def test_new_run_records_the_policy_it_ran_with(self, resumable, db):
        resumable._on_new_run_clicked()
        resumable.skip_on_error_radio.setChecked(True)
        resumable._frozen_selection = ["point_history_270101"]

        self._start(resumable)

        with db.session_scope() as s:
            newest = s.query(MigrationHistory).order_by(MigrationHistory.id.desc()).first()
            assert newest.id == 2
            assert newest.error_strategy == "skip"

    def test_resume_from_a_fresh_window_uses_stop(self, resumable):
        """기록이 없는 이력(이 컬럼 이전에 만든 것)은 화면 값으로 고정된다 — 기본값 '중단'."""
        resumable._on_resume_clicked()

        worker = self._start(resumable)

        assert worker.skip_on_error is False

    def test_policy_chosen_before_resume_is_the_one_that_runs(self, resumable):
        resumable.skip_on_error_radio.setChecked(True)
        resumable._on_resume_clicked()

        worker = self._start(resumable)

        assert not resumable.stop_on_error_radio.isEnabled()
        assert worker.skip_on_error is True


class TestResumeWithNothingPending:
    """계획의 파티션이 모두 끝났는데 이력만 미완료로 남은 경우(마지막 정리 단계에서 실패).

    재개 목록이 비어 있다고 범위 페이지의 목록 선택을 대신 쓰면, 그 선택이 옛 이력 번호로
    계획에 없는 파티션을 실행한다(가져오기는 대상 테이블을 비우고 다시 넣는다).
    """

    OTHER = ["point_history_270101", "point_history_270102"]

    def _show_other_partitions(self, dlg) -> None:
        module = (
            archive_mod if isinstance(dlg, archive_mod.FileArchiveMigrationDialog) else wizard_mod
        )
        dlg.discovered_partitions = [
            module.PartitionSummary(name, 100, module.TableType.POINT_HISTORY)
            for name in self.OTHER
        ]
        dlg._render_partition_list()

    def test_list_selection_is_never_adopted(self, resumable, db):
        resumable.source_connected = resumable.target_connected = True
        self._show_other_partitions(resumable)
        assert resumable.get_selected_partition_names() == self.OTHER
        resumable.resume_mode = True
        resumable.history_id = 1
        resumable._frozen_selection = []
        resumable.pages.setCurrentIndex(1)

        security = MagicMock(passphrase=None, allow_legacy_unverified=False)
        with (
            patch.object(archive_mod.QMessageBox, "warning") as archive_warning,
            patch.object(wizard_mod.QMessageBox, "warning") as wizard_warning,
            patch.object(archive_mod, "prompt_archive_security", return_value=security),
            patch.object(archive_mod, "PostgresToFileArchiveWorker") as export_worker,
            patch.object(archive_mod, "FileToPostgresArchiveWorker") as import_worker,
            patch.object(wizard_mod, "CopyMigrationWorker") as copy_worker,
        ):
            resumable.go_next()
            resumable._refresh_summary()
            resumable.start_migration()
        _settle(resumable)

        assert resumable._frozen_selection == []
        export_worker.assert_not_called()
        import_worker.assert_not_called()
        copy_worker.assert_not_called()
        assert archive_warning.called or wizard_warning.called
        assert _counts(db) == (1, len(PLAN)), "새 이력이나 체크포인트가 생기면 안 됩니다"


def _complete_every_checkpoint(db) -> None:
    with db.session_scope() as s:
        s.query(Checkpoint).update({"status": "completed", "rows_processed": 100})


def _history_status(db, history_id: int) -> str | None:
    with db.session_scope() as s:
        return s.query(MigrationHistory.status).filter_by(id=history_id).scalar()


class TestNothingPendingNeverStartsANewRun:
    """계획의 파티션이 모두 완료로 기록됐는데 이력만 미완료인 작업을 다시 시작하려 할 때.

    중단 버튼을 마지막 파티션이 끝나는 순간에 눌렀거나, 모든 파티션이 끝난 뒤의 정리 단계에서
    오류가 나면 이 상태가 된다. 예전에는 같은 창에서 '이어서 시작'·'다시 시도'를 누르면
    미완료가 0개라 재개로 바뀌지 않고, 처음 실행의 목록으로 **새 이력**을 만들어 계획 전체를
    다시 실행했다.
    """

    def _start(self, dlg):
        security = MagicMock(passphrase=None, allow_legacy_unverified=False)
        dlg.source_connected = dlg.target_connected = True
        with (
            patch.object(wizard_mod.QMessageBox, "information") as information,
            patch.object(archive_mod, "prompt_archive_security", return_value=security),
            patch.object(archive_mod, "PostgresToFileArchiveWorker") as export_worker,
            patch.object(archive_mod, "FileToPostgresArchiveWorker") as import_worker,
            patch.object(wizard_mod, "CopyMigrationWorker") as copy_worker,
        ):
            dlg.start_migration()
        _settle(dlg)
        return information, [export_worker, import_worker, copy_worker]

    def test_restart_in_the_same_window_creates_no_history_and_runs_nothing(self, resumable, db):
        _complete_every_checkpoint(db)
        resumable.history_id = 1
        resumable._frozen_selection = list(PLAN)  # 처음 실행 때 굳은 목록
        resumable.pages.setCurrentIndex(2)

        information, workers = self._start(resumable)

        assert _counts(db) == (1, len(PLAN)), "새 이력이나 체크포인트를 만들었습니다"
        for worker_cls in workers:
            worker_cls.assert_not_called()
        information.assert_called_once()
        assert "다시 실행할 것이 없습니다" in information.call_args.args[2]
        assert resumable.resume_mode is False
        assert _history_status(db, 1) == "running", "이력 상태는 건드리지 않는다"

    def test_resume_from_the_first_page_explains_instead_of_entering_a_dead_end(
        self, resumable, db
    ):
        _complete_every_checkpoint(db)
        resumable._check_incomplete_migration()

        with patch.object(wizard_mod.QMessageBox, "information") as information:
            resumable._on_resume_clicked()

        information.assert_called_once()
        assert resumable.resume_mode is False
        assert resumable.history_id is None
        assert resumable.pages.currentIndex() == 0, "실행할 것이 없는 실행 페이지로 들어갔습니다"
        assert resumable.stop_on_error_radio.isEnabled(), "재개하지 않았는데 범위를 잠갔습니다"
        assert _counts(db) == (1, len(PLAN))
        assert _history_status(db, 1) == "running"

    def test_pending_work_still_resumes(self, resumable, db):
        """미완료가 남아 있으면 기존대로 재개로 바뀐다(막는 범위가 넓어지지 않았는지)."""
        with db.session_scope() as s:
            s.query(Checkpoint).filter(Checkpoint.partition_name == PLAN[0]).update(
                {"status": "completed", "rows_processed": 100}
            )
        resumable.history_id = 1
        resumable._frozen_selection = list(PLAN)

        information, workers = self._start(resumable)

        information.assert_not_called()
        started = [w for w in workers if w.called]
        assert len(started) == 1
        assert started[0].call_args.args[1] == PLAN[1:]
        assert resumable.resume_mode is True
        assert _counts(db) == (1, len(PLAN))


class TestArchiveResumeIgnoresTheList:
    """아카이브 재개는 범위 페이지의 목록 선택을 실행 대상으로 쓰지 않는다."""

    OTHER = ["point_history_270101", "point_history_270102"]

    def _show_other_partitions(self, dlg) -> None:
        dlg.discovered_partitions = [
            archive_mod.PartitionSummary(name, 100, archive_mod.TableType.POINT_HISTORY)
            for name in self.OTHER
        ]
        dlg._render_partition_list()
        dlg._update_counts()

    def _start(self, dlg):
        security = MagicMock(passphrase=None, allow_legacy_unverified=False)
        with (
            patch.object(archive_mod, "prompt_archive_security", return_value=security),
            patch.object(archive_mod, "PostgresToFileArchiveWorker") as worker_cls,
            patch.object(archive_mod.QMessageBox, "warning") as warning,
        ):
            dlg.start_migration()
        _settle(dlg)
        return worker_cls, warning

    def test_resume_runs_the_plan_even_if_the_list_shows_something_else(self, qtbot, db, tmp_path):
        profile = _archive_profile(tmp_path)
        _planned_history(profile)
        dlg = _archive(qtbot, profile)
        dlg._on_resume_clicked()

        dlg.go_back()
        self._show_other_partitions(dlg)
        dlg.go_next()
        worker_cls, _ = self._start(dlg)

        assert dlg.pages.currentIndex() == 2
        worker_cls.assert_called_once()
        assert worker_cls.call_args.args[1] == PLAN

    def test_resume_with_nothing_pending_does_not_fall_back_to_the_list(self, qtbot, db, tmp_path):
        """미완료가 0개인 재개에서 목록 선택이 '완료여부 확인' 없이 옛 이력으로 실행되면 안 된다."""
        profile = _archive_profile(tmp_path)
        hid = _planned_history(profile)
        dlg = _archive(qtbot, profile)
        dlg.resume_mode = True
        dlg.history_id = hid
        dlg._frozen_selection = []
        dlg.pages.setCurrentIndex(1)
        self._show_other_partitions(dlg)
        assert dlg.get_selected_partition_names() == self.OTHER

        with patch.object(archive_mod.QMessageBox, "warning"):
            dlg.go_next()
        worker_cls, warning = self._start(dlg)

        assert dlg._frozen_selection == []
        worker_cls.assert_not_called()
        warning.assert_called_once()
        assert _counts(db) == (1, len(PLAN)), "새 이력이나 체크포인트가 생기면 안 됩니다"


# ---------------------------------------------------------------- M-12


@pytest.fixture
def window():
    """MainWindow를 띄우지 않고 메서드만 떼어 검사한다(test_restricted_mode와 같은 방식).

    검사 대상이 부르는 보조 메서드는 실제 구현을 묶어 둔다 — 목으로 두면 판단이 사라진다.
    """
    win = MagicMock()
    win.license_state = None
    win.vm.current_profile = MagicMock(id=1)
    win.vm.current_profile.name = "p"
    for name in (
        "_delete_with_unfinished_work",
        "_confirm_identity_change",
        "_recorded_endpoint_fingerprints",
    ):
        setattr(win, name, getattr(MainWindow, name).__get__(win))
    return win


class TestProfileDeleteGuard:
    def test_profile_without_unfinished_work_is_deleted(self, window):
        window.vm.history_manager.count_incomplete_histories.return_value = 0

        with patch("src.ui.main_window.QMessageBox.question", return_value=YES):
            MainWindow.delete_connection(window)

        window.vm.delete_profile.assert_called_once_with(1)
        window.vm.history_manager.abandon_incomplete_histories.assert_not_called()

    def test_unfinished_work_blocks_plain_delete(self, window):
        window.vm.history_manager.count_incomplete_histories.return_value = 2

        with (
            patch("src.ui.main_window.QMessageBox.question", return_value=NO),
            patch("src.ui.main_window.QMessageBox.warning"),
        ):
            MainWindow.delete_connection(window)

        window.vm.delete_profile.assert_not_called()
        window.vm.history_manager.abandon_incomplete_histories.assert_not_called()

    def test_delete_with_unfinished_work_abandons_it_first(self, window):
        """삭제를 고르면 미완료 작업을 명시적으로 폐기한 뒤에만 지운다 — orphan 금지."""
        window.vm.history_manager.count_incomplete_histories.return_value = 2
        order: list[str] = []
        window.vm.history_manager.abandon_incomplete_histories.side_effect = lambda pid: (
            order.append("abandon") or 2
        )
        window.vm.delete_profile.side_effect = lambda pid: order.append("delete") or True

        with (
            patch("src.ui.main_window.QMessageBox.question", return_value=YES),
            patch("src.ui.main_window.QMessageBox.warning"),
        ):
            MainWindow.delete_connection(window)

        window.vm.history_manager.abandon_incomplete_histories.assert_called_once_with(1)
        assert order == ["abandon", "delete"]

    def test_lookup_failure_blocks_delete(self, window):
        """판정 실패 시 삭제는 막는다(재개 게이트와 반대 — 여기선 막는 쪽이 안전)."""
        window.vm.history_manager.count_incomplete_histories.side_effect = RuntimeError("db")

        with (
            patch("src.ui.main_window.QMessageBox.question", return_value=YES) as question,
            patch("src.ui.main_window.QMessageBox.critical"),
        ):
            MainWindow.delete_connection(window)

        window.vm.delete_profile.assert_not_called()
        question.assert_not_called()


class TestProfileEditIdentityWarning:
    def _edit(self, window, new_src, new_dst, answer):
        window.vm.current_profile = _profile()
        window.vm.history_manager.count_incomplete_histories.return_value = 1
        with (
            patch("src.ui.main_window.ConnectionDialog") as dialog,
            patch("src.ui.main_window.QMessageBox.question", return_value=answer) as question,
        ):
            dialog.return_value.exec.return_value = True
            dialog.return_value.get_profile_data.return_value = {
                "name": "p",
                "source_config": new_src,
                "target_config": new_dst,
            }
            MainWindow.edit_connection(window)
        return question

    def test_password_only_edit_saves_without_asking(self, window):
        question = self._edit(window, dict(SRC, password="x"), dict(DST, password="y"), NO)
        question.assert_not_called()
        window.vm.update_profile.assert_called_once()

    def test_identity_edit_with_unfinished_work_asks_and_can_cancel(self, window):
        question = self._edit(window, SRC, dict(DST, database="temp"), NO)
        question.assert_called_once()
        window.vm.update_profile.assert_not_called()

    def test_identity_edit_confirmed_saves(self, window):
        self._edit(window, SRC, dict(DST, database="temp"), YES)
        window.vm.update_profile.assert_called_once()


class TestLockedProfileIdentityWarning:
    """잠긴 프로필(w1-secrets)은 설정이 기본값이라 profile 설정과 비교할 수 없다.

    복호화하지 못한 프로필의 설정은 localhost:5432 같은 기본값이므로, 예전처럼 profile
    설정과 비교하면 같은 endpoint를 다시 입력해도 '변경됨'으로 판정돼 재개 불가 경고가
    잘못 뜬다. 잠긴 프로필은 미완료 이력에 기록된 endpoint 지문과 비교한다.
    """

    def _edit_locked(self, window, history, new_src, new_dst, answer=NO):
        db_row = MagicMock(id=1, created_at=None, updated_at=None)
        db_row.name = "p"
        locked = ConnectionProfile.locked_from_db_model(db_row, "키 없음")
        window.vm.current_profile = locked
        window.vm.history_manager.count_incomplete_histories.return_value = 1
        window.vm.history_manager.get_incomplete_history.return_value = history
        with (
            patch("src.ui.main_window.ConnectionDialog") as dialog,
            patch("src.ui.main_window.QMessageBox.question", return_value=answer) as question,
        ):
            dialog.return_value.exec.return_value = True
            dialog.return_value.get_profile_data.return_value = {
                "name": "p",
                "source_config": new_src,
                "target_config": new_dst,
            }
            MainWindow.edit_connection(window)
        return question

    @staticmethod
    def _history(src, dst):
        from src.models.history import MigrationHistoryItem, endpoint_fingerprint

        return MigrationHistoryItem(
            id=7,
            profile_id=1,
            status="failed",
            plan_version=1,
            source_fingerprint=endpoint_fingerprint(src),
            target_fingerprint=endpoint_fingerprint(dst),
        )

    def test_reentering_recorded_endpoint_saves_without_warning(self, window):
        question = self._edit_locked(window, self._history(SRC, DST), SRC, DST)
        question.assert_not_called()
        window.vm.update_profile.assert_called_once()

    def test_different_endpoint_than_recorded_still_warns(self, window):
        question = self._edit_locked(
            window, self._history(SRC, DST), SRC, dict(DST, database="temp")
        )
        question.assert_called_once()
        window.vm.update_profile.assert_not_called()

    def test_legacy_history_without_fingerprint_warns(self, window):
        from src.models.history import MigrationHistoryItem

        legacy = MigrationHistoryItem(id=7, profile_id=1, status="failed")
        question = self._edit_locked(window, legacy, SRC, DST)
        question.assert_called_once()
