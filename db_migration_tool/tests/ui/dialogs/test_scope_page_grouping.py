"""범위 선택 페이지의 묶음(박스) 구분.

현장 요청(2026-12-07): 무엇을 옮길지 고르는 체크박스가 에러 처리·배치 크기 같은 실행 옵션과
한 박스 안에 같은 모양의 줄로 이어져 있어, 서로 다른 선택이라는 것을 알아보기 어렵고 놓친다.
항목 선택은 자기 박스를 가져야 한다.
"""

import pytest
from PySide6.QtWidgets import QGroupBox, QWidget

from tests.ui.dialogs.test_dialog_fits_screen import _make_archive_dialog, _make_wizard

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


def test_table_types_have_their_own_box(dialog):
    boxes = {id(_enclosing_groups(cb)[0]) for cb in dialog.table_type_checkboxes.values()}
    assert len(boxes) == 1, "항목 체크박스는 한 박스에 모여 있어야 합니다"

    box = _enclosing_groups(next(iter(dialog.table_type_checkboxes.values())))[0]
    assert box.title() == "마이그레이션 항목"


def test_run_options_are_in_a_different_box_from_table_types(dialog):
    items_box = _enclosing_groups(next(iter(dialog.table_type_checkboxes.values())))[0]
    options_box = _enclosing_groups(dialog.stop_on_error_radio)[0]

    assert options_box is not items_box
    assert options_box.title() == "실행 옵션"
    assert _enclosing_groups(dialog.skip_on_error_radio)[0] is options_box


def test_scope_boxes_are_siblings_not_nested(dialog):
    """박스 안의 박스는 위계를 흐린다. 범위 페이지의 박스는 모두 같은 층에 둔다."""
    scope_widgets = [
        next(iter(dialog.table_type_checkboxes.values())),
        dialog.stop_on_error_radio,
        dialog.start_date_edit,
        dialog.partition_list,
    ]
    for widget in scope_widgets:
        assert len(_enclosing_groups(widget)) == 1


def test_wizard_copy_options_stay_with_run_options(qapp):
    wizard = _make_wizard()
    try:
        options_box = _enclosing_groups(wizard.stop_on_error_radio)[0]
        assert _enclosing_groups(wizard.batch_size_spin)[0] is options_box
        assert _enclosing_groups(wizard.copy_mode_combo)[0] is options_box
        assert _enclosing_groups(wizard.server_copy_warning)[0] is options_box
    finally:
        wizard.deleteLater()
