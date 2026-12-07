"""이력에 남기는 에러 처리 값(중단/건너뛰기)."""

from __future__ import annotations

import pytest

import src.database.local_db as local_db_module
from src.models.history import HistoryManager
from src.models.profile import ConnectionProfile

PG = {"host": "h", "port": 5432, "database": "d", "username": "u"}
PLAN = ["point_history_260101", "point_history_260102"]


@pytest.fixture
def manager(tmp_path, monkeypatch):
    db = local_db_module.LocalDatabase()
    db.db_path = str(tmp_path / "history.db")
    db.initialize()
    monkeypatch.setattr(local_db_module, "_db_instance", db, raising=False)
    yield HistoryManager()
    db.close()


def _profile() -> ConnectionProfile:
    return ConnectionProfile(id=1, name="p", source_config=dict(PG), target_config=dict(PG))


@pytest.mark.parametrize("value", ["stop", "skip", None])
def test_value_round_trips(manager, value):
    created = manager.create_planned_history(_profile(), PLAN, "a", "b", error_strategy=value)

    assert created.error_strategy == value
    assert manager.get_history(created.id).error_strategy == value
    assert manager.get_incomplete_history(1).error_strategy == value


def test_unknown_value_is_refused_and_nothing_is_written(manager):
    with pytest.raises(ValueError, match="error_strategy"):
        manager.create_planned_history(_profile(), PLAN, "a", "b", error_strategy="explode")

    assert manager.get_all_history() == []


def test_policy_is_not_part_of_the_plan_fingerprint(manager):
    """에러 처리는 '무엇을 옮기는가'가 아니다. 지문에 넣으면 기존 이력의 재개 검증이 깨진다."""
    stop = manager.create_planned_history(_profile(), PLAN, "a", "b", error_strategy="stop")
    skip = manager.create_planned_history(_profile(), PLAN, "a", "b", error_strategy="skip")

    assert stop.plan_fingerprint == skip.plan_fingerprint
    assert manager.prepare_resume(skip.id, _profile()).allowed
