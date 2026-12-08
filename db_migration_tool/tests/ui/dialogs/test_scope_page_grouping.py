"""범위 선택 페이지의 묶음(박스) 구분.

현장 요청(2026-12-07): 무엇을 옮길지 고르는 체크박스가 에러 처리·배치 크기 같은 실행 옵션과
한 박스 안에 같은 모양의 줄로 이어져 있어, 서로 다른 선택이라는 것을 알아보기 어렵고 놓친다.
2026-12-08 요청으로 설정 종류마다 박스를 나눴다.
"""

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QGroupBox, QListWidgetItem, QWidget

from src.core.table_types import TableType
from src.ui import theme
from tests.ui.dialogs.test_dialog_fits_screen import (
    _make_archive_dialog,
    _make_wizard,
    styled_app,  # noqa: F401  (픽스처)
)

DIALOG_FACTORIES = [
    pytest.param(_make_wizard, id="wizard"),
    pytest.param(_make_archive_dialog, id="archive"),
]


def _enclosing_groups(widget: QWidget) -> list[QGroupBox]:
    """가까운 것부터, 이 위젯을 감싼 박스들."""
    groups = []
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QGroupBox):
            groups.append(parent)
        parent = parent.parentWidget()
    return groups


@pytest.fixture(params=DIALOG_FACTORIES)
def dialog(request, qapp):
    instance = request.param()
    yield instance
    instance.deleteLater()


def _section(widget: QWidget) -> QGroupBox:
    return _enclosing_groups(widget)[0]


def test_table_types_have_their_own_box(dialog):
    boxes = {id(_section(cb)) for cb in dialog.table_type_checkboxes.values()}
    assert len(boxes) == 1, "항목 체크박스는 한 박스에 모여 있어야 합니다"
    assert (
        _section(next(iter(dialog.table_type_checkboxes.values()))).title() == "마이그레이션 항목"
    )


def test_each_setting_has_its_own_titled_box(dialog):
    """설정 한 종류가 박스 하나다. 한 박스에 여러 설정을 줄로 이어 두면 놓친다."""
    expected = {
        "마이그레이션 항목": next(iter(dialog.table_type_checkboxes.values())),
        "에러 처리": dialog.stop_on_error_radio,
        "날짜 범위": dialog.start_date_edit,
        "파티션 찾기": dialog.discover_btn,
        "파티션 선택 (체크한 것만 실행)": dialog.partition_list,
    }
    if hasattr(dialog, "copy_mode_combo"):
        expected["COPY 모드"] = dialog.copy_mode_combo
        expected["배치 크기"] = dialog.batch_size_spin

    assert {title: _section(widget).title() for title, widget in expected.items()} == {
        title: title for title in expected
    }
    assert len({id(_section(widget)) for widget in expected.values()}) == len(expected)
    for widget in expected.values():
        assert len(_enclosing_groups(widget)) == 1, "박스 안에 박스를 넣지 않습니다"
        assert _section(widget).property("role") == "section"


def test_companion_widgets_share_the_box_of_what_they_control(dialog):
    partition_box = _section(dialog.partition_list)
    for widget in (
        dialog.select_all_btn,
        dialog.select_none_btn,
        dialog.select_pending_btn,
        dialog.partition_filter,
        dialog.partition_selected_label,
    ):
        assert _section(widget) is partition_box
    assert _section(dialog.skip_on_error_radio) is _section(dialog.stop_on_error_radio)
    assert _section(dialog.end_date_edit) is _section(dialog.start_date_edit)
    for button in dialog.preset_buttons:
        assert _section(button) is _section(dialog.start_date_edit)
    assert _section(dialog.check_completed_btn) is _section(dialog.discover_btn)
    if hasattr(dialog, "server_copy_warning"):
        assert _section(dialog.server_copy_warning) is _section(dialog.copy_mode_combo)


def test_whole_tile_is_clickable(dialog):
    """칸처럼 보이면 가장자리를 눌러도 선택돼야 한다(QCheckBox 기본은 글자 주변만 눌린다)."""
    dialog.resize(1000, 900)
    dialog.pages.setCurrentIndex(1)
    dialog.show()
    tile = dialog.table_type_checkboxes[TableType.TREND_HISTORY]
    QTest.mouseClick(tile, Qt.MouseButton.LeftButton, pos=QPoint(tile.width() - 2, 2))
    assert tile.isChecked()
    assert TableType.TREND_HISTORY in dialog.selected_table_types


def test_last_selected_tile_still_looks_selected(dialog):
    """마지막 하나는 끌 수 없어 비활성이지만, 꺼진 것처럼 보이면 안 된다."""
    tiles = dialog.table_type_checkboxes
    point, trend = tiles[TableType.POINT_HISTORY], tiles[TableType.TREND_HISTORY]
    assert not point.isEnabled() and point.property("pinned") is True

    trend.setChecked(True)
    assert point.isEnabled() and point.property("pinned") is False

    point.setChecked(False)
    assert not trend.isEnabled() and trend.property("pinned") is True


def test_resume_lock_does_not_present_tiles_as_the_run_target(dialog):
    """재개의 실행 대상은 항목 체크가 아니라 원래 계획이다. 선택된 모양으로 강조하지 않는다."""
    assert dialog.resume_lock_notice.isHidden()

    dialog.resume_mode = True
    dialog._lock_options_for_resume()
    assert not dialog.resume_lock_notice.isHidden()
    assert not any(t.property("pinned") for t in dialog.table_type_checkboxes.values())
    assert not any(t.isEnabled() for t in dialog.table_type_checkboxes.values())

    dialog._on_new_run_clicked()
    assert dialog.resume_lock_notice.isHidden()
    assert dialog.table_type_checkboxes[TableType.POINT_HISTORY].property("pinned") is True


def _top_border_color(widget: QWidget) -> str:
    image = widget.grab().toImage()
    return image.pixelColor(image.width() // 2, 0).name()


def test_keyboard_focus_is_visible_on_tiles_and_buttons(styled_app, dialog):  # noqa: F811
    """선택된 타일과 id·variant로 꾸민 버튼도 Tab으로 왔을 때 테두리가 바뀌어야 한다."""
    dialog.pages.setCurrentIndex(1)
    tiles = dialog.table_type_checkboxes
    tiles[TableType.TREND_HISTORY].setChecked(True)  # 선택된 타일 두 개가 모두 켜진 상태
    dialog.show()
    dialog.activateWindow()
    for widget in (
        tiles[TableType.TREND_HISTORY],
        tiles[TableType.ENERGY_DISPLAY],
        dialog.preset_buttons[0],
        dialog.discover_btn,
    ):
        dialog.partition_filter.setFocus()
        styled_app.processEvents()
        assert _top_border_color(widget) != theme.FOCUS
        widget.setFocus(Qt.FocusReason.TabFocusReason)
        styled_app.processEvents()
        if not widget.hasFocus():
            pytest.skip("창이 활성화되지 않아 포커스를 줄 수 없는 환경")
        assert _top_border_color(widget) == theme.FOCUS, widget.text()


def test_one_check_updates_the_totals_once(qapp, dialog, monkeypatch):
    """itemChanged가 두 번 연결되면 체크 한 번에 합계를 두 번 계산한다."""
    calls = []
    monkeypatch.setattr(dialog, "_update_counts", lambda: calls.append(1))
    item = QListWidgetItem("point_history_261208")
    item.setCheckState(Qt.CheckState.Unchecked)
    dialog.partition_list.addItem(item)
    calls.clear()
    item.setCheckState(Qt.CheckState.Checked)
    assert len(calls) == 1
