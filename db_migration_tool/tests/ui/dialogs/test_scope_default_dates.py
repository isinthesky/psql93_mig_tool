"""범위 페이지의 기본 날짜.

두 마법사의 기본 범위가 달랐다(DB 마법사: 최근 7일, 아카이브 마법사: 오늘). 하루치만 옮기려다
날짜를 바꾸지 않으면 DB 마법사에서는 7일치 파티션이 모두 선택됐다. 기본은 오늘 하루로 통일하고,
넓은 범위는 프리셋 버튼(최근 7일·30일)이나 날짜 입력으로 사용자가 고른다.
"""

import pytest
from PySide6.QtCore import QDate

from tests.ui.dialogs.test_dialog_fits_screen import _make_archive_dialog, _make_wizard


@pytest.mark.parametrize(
    "factory",
    [pytest.param(_make_wizard, id="wizard"), pytest.param(_make_archive_dialog, id="archive")],
)
def test_default_date_range_is_today_only(qapp, factory):
    before = QDate.currentDate()
    dialog = factory()
    after = QDate.currentDate()
    try:
        # 자정을 넘기는 순간에 만들어졌어도 통과하도록 앞뒤 날짜를 모두 허용한다.
        assert dialog.start_date_edit.date() in (before, after)
        assert dialog.end_date_edit.date() == dialog.start_date_edit.date()
    finally:
        dialog.deleteLater()
