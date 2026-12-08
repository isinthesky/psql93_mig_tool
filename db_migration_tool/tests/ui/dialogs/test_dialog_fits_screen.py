"""대화상자가 화면 가용 영역 안에 들어가는지 확인한다.

1.2.5에서 마법사 높이를 1200으로 키운 뒤 1920×1080 화면에서 맨 아래 버튼 줄이 화면 밖으로
나가 '다음'·'시작'을 누를 수 없었다(2026-12-07 현장 보고). 화면이 작거나 배율이 높아도
이동 버튼 줄은 항상 창 안에 보여야 한다.
"""

from unittest.mock import MagicMock, patch

import pytest
import qdarkstyle
from PySide6.QtCore import QPoint, QSize

import src.ui.dialogs.file_archive_migration_dialog as archive_mod
import src.ui.dialogs.migration_wizard_dialog as wizard_mod
from src.ui import theme
from src.ui.widgets import window_sizing
from src.ui.widgets.window_sizing import FRAME_ALLOWANCE, ScrollablePage

# 1920×1080 모니터에서 작업 표시줄을 뺀 가용 크기(논리 픽셀)
SCREEN_1080P_100 = QSize(1920, 1040)
SCREEN_1080P_125 = QSize(1536, 824)
SCREEN_1080P_150 = QSize(1280, 680)
SCREEN_1440P = QSize(2560, 1400)


@pytest.fixture
def styled_app(qapp):
    """실제 앱과 같은 스타일. 스타일이 없으면 최소 크기가 작게 나와 잘림을 놓친다."""
    previous = qapp.styleSheet()
    qapp.setStyleSheet(qdarkstyle.load_stylesheet(qt_api="pyside6") + theme.build_stylesheet())
    yield qapp
    qapp.setStyleSheet(previous)


def _use_screen(monkeypatch, available: QSize) -> None:
    monkeypatch.setattr(window_sizing, "available_size", lambda _widget: available)


def _make_wizard():
    profile = MagicMock()
    profile.id = 1
    profile.name = "테스트 프로필"
    profile.source_config = {}
    profile.target_config = {}
    with (
        patch.object(wizard_mod, "HistoryManager") as history_manager,
        patch.object(wizard_mod, "CheckpointManager"),
        patch.object(wizard_mod.MigrationWizardDialog, "check_connections", lambda self: None),
    ):
        history_manager.return_value.get_incomplete_history.return_value = None
        return wizard_mod.MigrationWizardDialog(None, profile)


def _make_archive_dialog():
    profile = MagicMock()
    profile.id = 1
    profile.name = "아카이브 프로필"
    profile.migration_mode = "postgres_to_file"
    profile.source_kind = "postgres"
    profile.target_kind = "file"
    profile.source_config = {}
    profile.target_config = {"archive_path": "D:/archive"}
    with (
        patch.object(archive_mod, "HistoryManager") as history_manager,
        patch.object(archive_mod, "CheckpointManager"),
        patch.object(
            archive_mod.FileArchiveMigrationDialog, "check_connections", lambda self: None
        ),
    ):
        history_manager.return_value.get_incomplete_history.return_value = None
        return archive_mod.FileArchiveMigrationDialog(None, profile)


def _bottom_in_dialog(dialog, widget) -> int:
    return widget.mapTo(dialog, QPoint(0, 0)).y() + widget.height()


def _is_fully_visible(widget) -> bool:
    """스크롤 영역 등에 가려지지 않고 전체가 보이는가."""
    return widget.visibleRegion().boundingRect() == widget.rect()


def _current_scroll_page(dialog) -> ScrollablePage:
    page = dialog.pages.currentWidget()
    return page if isinstance(page, ScrollablePage) else page.findChild(ScrollablePage)


def _scroll_range(dialog) -> int:
    """현재 페이지에서 세로로 스크롤해야 하는 픽셀 수(0이면 스크롤 없음)."""
    return _current_scroll_page(dialog).verticalScrollBar().maximum()


DIALOG_FACTORIES = [
    pytest.param(_make_wizard, id="wizard"),
    pytest.param(_make_archive_dialog, id="archive"),
]
SMALL_SCREENS = [
    pytest.param(SCREEN_1080P_100, id="1080p-100%"),
    pytest.param(SCREEN_1080P_125, id="1080p-125%"),
    pytest.param(SCREEN_1080P_150, id="1080p-150%"),
]


@pytest.mark.parametrize("factory", DIALOG_FACTORIES)
@pytest.mark.parametrize("available", SMALL_SCREENS)
def test_navigation_row_stays_inside_the_screen_on_every_page(
    styled_app, monkeypatch, factory, available
):
    _use_screen(monkeypatch, available)
    dialog = factory()
    try:
        dialog.show()
        styled_app.processEvents()

        assert dialog.height() <= available.height() - FRAME_ALLOWANCE.height()
        assert dialog.width() <= available.width() - FRAME_ALLOWANCE.width()

        for index in range(dialog.pages.count()):
            dialog.pages.setCurrentIndex(index)
            styled_app.processEvents()

            assert dialog.height() <= available.height() - FRAME_ALLOWANCE.height(), (
                f"{index + 1}단계에서 창이 화면보다 커졌습니다"
            )
            assert _bottom_in_dialog(dialog, dialog.close_btn) <= dialog.height(), (
                f"{index + 1}단계에서 이동 버튼 줄이 창 밖으로 나갔습니다"
            )
            assert _is_fully_visible(dialog.close_btn)
            if dialog.next_btn.isVisible():  # 마지막 단계에서는 '다음'을 숨긴다
                assert _is_fully_visible(dialog.next_btn)
    finally:
        dialog.close()
        dialog.deleteLater()


@pytest.mark.parametrize("factory", DIALOG_FACTORIES)
@pytest.mark.parametrize("available", SMALL_SCREENS)
def test_run_buttons_are_never_scrolled_out_of_view(styled_app, monkeypatch, factory, available):
    """실행 중에는 창을 닫을 수 없다. 시작·작업 취소는 화면이 작아도 가려지면 안 된다."""
    _use_screen(monkeypatch, available)
    dialog = factory()
    try:
        dialog.show()
        dialog.pages.setCurrentIndex(dialog.pages.count() - 1)
        styled_app.processEvents()

        for button in (dialog.start_btn, dialog.cancel_btn):
            assert _is_fully_visible(button), f"{button.text()} 버튼이 가려졌습니다"
            assert _bottom_in_dialog(dialog, button) <= dialog.height()
    finally:
        dialog.close()
        dialog.deleteLater()


@pytest.mark.parametrize("factory", DIALOG_FACTORIES)
def test_run_page_needs_no_scrolling_at_1080p_100_percent(styled_app, monkeypatch, factory):
    """가장 흔한 현장 화면에서는 '시작' 줄까지 스크롤 없이 보인다."""
    _use_screen(monkeypatch, SCREEN_1080P_100)
    dialog = factory()
    try:
        dialog.show()
        dialog.pages.setCurrentIndex(dialog.pages.count() - 1)
        styled_app.processEvents()

        assert _scroll_range(dialog) == 0
    finally:
        dialog.close()
        dialog.deleteLater()


def test_small_first_page_does_not_scroll_because_of_larger_hidden_pages(styled_app, monkeypatch):
    _use_screen(monkeypatch, SCREEN_1080P_150)
    dialog = _make_wizard()
    try:
        dialog.show()
        dialog.pages.setCurrentIndex(0)
        styled_app.processEvents()

        assert _scroll_range(dialog) == 0
    finally:
        dialog.close()
        dialog.deleteLater()


@pytest.mark.parametrize(
    ("factory", "preferred"),
    [
        pytest.param(_make_wizard, QSize(1000, 1200), id="wizard"),
        pytest.param(_make_archive_dialog, QSize(980, 900), id="archive"),
    ],
)
def test_large_screen_opens_at_preferred_size_without_scrolling(
    styled_app, monkeypatch, factory, preferred
):
    """화면이 넉넉하면 선호 크기로 열고, 내용이 더 크면 내용이 다 보이는 크기까지 키운다.

    픽셀 값을 고정하지 않는다. 내용 크기는 글꼴·플랫폼 스타일(Windows/macOS/offscreen)마다 다르다.
    """
    _use_screen(monkeypatch, SCREEN_1440P)
    dialog = factory()
    try:
        dialog.show()
        styled_app.processEvents()

        assert dialog.size() == preferred.expandedTo(dialog.sizeHint())
        for index in range(dialog.pages.count()):
            dialog.pages.setCurrentIndex(index)
            styled_app.processEvents()
            assert _scroll_range(dialog) == 0
    finally:
        dialog.close()
        dialog.deleteLater()


@pytest.mark.parametrize("factory", DIALOG_FACTORIES)
@pytest.mark.parametrize("available", SMALL_SCREENS)
def test_pages_never_need_horizontal_scrolling(styled_app, monkeypatch, factory, available):
    """세로 스크롤 막대가 생겨 폭이 줄어도 가로로는 넘치지 않는다."""
    _use_screen(monkeypatch, available)
    dialog = factory()
    try:
        dialog.show()
        for index in range(dialog.pages.count()):
            dialog.pages.setCurrentIndex(index)
            styled_app.processEvents()
            assert _current_scroll_page(dialog).horizontalScrollBar().maximum() == 0, (
                f"{index + 1}단계에 가로 스크롤이 생겼습니다"
            )
    finally:
        dialog.close()
        dialog.deleteLater()


def _pump(app) -> None:
    # LayoutRequest는 한 단계씩 위로 전달된다(페이지 → 틀 → 스크롤 영역).
    for _ in range(5):
        app.processEvents()


def test_scope_page_scroll_follows_a_warning_that_appears_later(styled_app, monkeypatch):
    """범위 페이지를 보는 중에 경고 문구가 나타나면 그만큼 스크롤 범위가 늘어야 한다."""
    _use_screen(monkeypatch, SCREEN_1080P_150)
    dialog = _make_wizard()
    try:
        dialog.show()
        dialog.pages.setCurrentIndex(1)
        _pump(styled_app)
        scroll = _current_scroll_page(dialog)
        page = scroll._page
        before_min = page.minimumSizeHint().height()
        before_range = scroll.verticalScrollBar().maximum()
        assert before_range > 0, (
            "이 화면 크기에서는 범위 페이지가 스크롤돼야 테스트가 의미 있습니다"
        )

        dialog.server_copy_warning.show()
        _pump(styled_app)

        grown = page.minimumSizeHint().height() - before_min
        assert grown > 0
        assert page.height() >= page.minimumSizeHint().height()
        assert scroll.verticalScrollBar().maximum() == before_range + grown
    finally:
        dialog.close()
        dialog.deleteLater()


@pytest.mark.parametrize("show_insecure_row", [False, True], ids=["default", "ssl-require"])
@pytest.mark.parametrize("available", SMALL_SCREENS)
def test_connection_dialog_keeps_save_and_cancel_inside_the_screen(
    styled_app, monkeypatch, available, show_insecure_row
):
    """연결 설정 창도 화면보다 커지면 저장/취소를 누를 수 없다."""
    from PySide6.QtWidgets import QDialogButtonBox

    from src.ui.dialogs.connection_dialog import ConnectionDialog

    _use_screen(monkeypatch, available)
    dialog = ConnectionDialog(None)
    try:
        dialog.show()
        if show_insecure_row:
            # SSL 'require'를 고르면 위험 승인 줄이 하나 더 나타난다.
            for widgets in dialog.endpoint_widgets.values():
                if "ssl_allow_insecure" in widgets:
                    widgets["ssl_allow_insecure"].setVisible(True)
        _pump(styled_app)

        limit = available - window_sizing.FRAME_ALLOWANCE
        assert dialog.height() <= limit.height()
        assert dialog.width() <= limit.width()
        for button in dialog.findChild(QDialogButtonBox).buttons():
            assert _is_fully_visible(button)
            assert _bottom_in_dialog(dialog, button) <= dialog.height()
    finally:
        dialog.close()
        dialog.deleteLater()


def test_connection_dialog_needs_no_scrolling_on_a_large_screen(styled_app, monkeypatch):
    """화면에 여유가 있으면 스크롤 없이 다 보여야 한다(몇 픽셀짜리 스크롤 막대가 생기면 안 된다)."""
    from src.ui.dialogs.connection_dialog import ConnectionDialog

    _use_screen(monkeypatch, SCREEN_1440P)
    dialog = ConnectionDialog(None)
    try:
        dialog.show()
        _pump(styled_app)

        for index in range(dialog.tab_widget.count()):
            dialog.tab_widget.setCurrentIndex(index)
            _pump(styled_app)
            page = dialog.tab_widget.currentWidget()
            assert page.verticalScrollBar().maximum() == 0
            assert page.horizontalScrollBar().maximum() == 0
    finally:
        dialog.close()
        dialog.deleteLater()
