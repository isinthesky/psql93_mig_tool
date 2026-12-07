"""창 크기를 화면 가용 영역에 맞추는 규칙 테스트

1.2.5에서 마법사 높이를 1200으로 키운 뒤 1920×1080 화면에서 맨 아래 버튼 줄
(닫기 … 이전 다음, 시작)이 화면 밖으로 나갔다. 선호 크기는 그대로 두되 화면보다
커지지 않게 한다.
"""

import pytest
from PySide6.QtCore import QPoint, QRect, QSize

from src.ui.widgets.window_sizing import FRAME_ALLOWANCE, clamp_to_available, position_within


class TestClampToAvailable:
    def test_large_screen_keeps_preferred_size(self):
        # 2560×1440, 작업 표시줄 제외
        assert clamp_to_available(QSize(1000, 1200), QSize(2560, 1400)) == QSize(1000, 1200)

    @pytest.mark.parametrize(
        "available",
        [
            QSize(1920, 1040),  # 1080p 100%
            QSize(1536, 824),  # 1080p 125%
            QSize(1280, 680),  # 1080p 150%
        ],
    )
    def test_never_exceeds_available_area_minus_frame(self, available):
        size = clamp_to_available(QSize(1000, 1200), available)

        assert size.width() <= available.width() - FRAME_ALLOWANCE.width()
        assert size.height() <= available.height() - FRAME_ALLOWANCE.height()

    def test_only_the_overflowing_axis_shrinks(self):
        size = clamp_to_available(QSize(1000, 1200), QSize(1920, 1040))

        assert size.width() == 1000
        assert size.height() == 1040 - FRAME_ALLOWANCE.height()

    def test_tiny_available_area_stays_positive(self):
        size = clamp_to_available(QSize(1000, 1200), QSize(10, 10))

        assert size.width() >= 1
        assert size.height() >= 1


def test_scrollable_page_hint_leaves_room_for_the_vertical_scrollbar(qapp):
    """높이가 모자라 세로 막대가 생겨도, 그 막대 폭 때문에 가로 스크롤까지 생기면 안 된다."""
    from PySide6.QtWidgets import QWidget

    from src.ui.widgets.window_sizing import ScrollablePage

    page = QWidget()
    page.setMinimumSize(400, 600)
    scroll = ScrollablePage(page)
    try:
        scroll.resize(scroll.sizeHint().width(), 300)
        scroll.show()
        qapp.processEvents()

        assert scroll.verticalScrollBar().maximum() > 0
        assert scroll.horizontalScrollBar().maximum() == 0
    finally:
        scroll.close()
        scroll.deleteLater()


def test_scrollable_page_does_not_scroll_at_its_hint_size(qapp):
    from PySide6.QtWidgets import QWidget

    from src.ui.widgets.window_sizing import ScrollablePage

    page = QWidget()
    page.setMinimumSize(400, 600)
    scroll = ScrollablePage(page)
    try:
        scroll.resize(scroll.sizeHint())
        scroll.show()
        qapp.processEvents()

        assert scroll.verticalScrollBar().maximum() == 0
        assert scroll.horizontalScrollBar().maximum() == 0
    finally:
        scroll.close()
        scroll.deleteLater()


def _pump(qapp):
    # LayoutRequest는 한 단계씩 위로 전달된다(페이지 → 틀 → 스크롤 영역).
    for _ in range(5):
        qapp.processEvents()


def test_scroll_range_follows_content_that_appears_after_show(qapp):
    """표시된 뒤 내용이 늘면(경고 문구가 나타나는 등) 스크롤 범위도 따라 늘어야 한다.

    갱신되지 않으면 늘어난 만큼 내용이 눌리거나 겹친다.
    """
    from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

    from src.ui.widgets.window_sizing import ScrollablePage

    page = QWidget()
    layout = QVBoxLayout(page)
    body = QLabel("본문")
    body.setFixedHeight(400)
    late = QLabel("나중에 나타나는 경고")
    late.setFixedHeight(120)
    late.hide()
    layout.addWidget(body)
    layout.addWidget(late)

    scroll = ScrollablePage(page)
    try:
        scroll.resize(300, 200)
        scroll.show()
        _pump(qapp)
        before = scroll.verticalScrollBar().maximum()

        late.show()
        _pump(qapp)

        assert scroll.verticalScrollBar().maximum() >= before + 120
        assert page.height() >= page.minimumSizeHint().height()

        late.hide()
        _pump(qapp)
        assert scroll.verticalScrollBar().maximum() == before
    finally:
        scroll.close()
        scroll.deleteLater()


def test_wrapped_text_scrolls_instead_of_being_clipped(qapp):
    """창을 좁혀 줄바꿈이 늘면 잘리지 않고 스크롤된다."""
    from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

    from src.ui.widgets.window_sizing import ScrollablePage

    page = QWidget()
    layout = QVBoxLayout(page)
    label = QLabel("줄바꿈이 필요한 긴 안내 문구입니다. " * 30)
    label.setWordWrap(True)
    layout.addWidget(label)

    scroll = ScrollablePage(page)
    try:
        scroll.resize(300, 120)
        scroll.show()
        _pump(qapp)

        assert label.height() >= label.heightForWidth(label.width())
        assert scroll.verticalScrollBar().maximum() > 0
    finally:
        scroll.close()
        scroll.deleteLater()


class TestPositionWithin:
    """창 위치를 화면 가용 영역 안으로 옮기는 계산."""

    AREA = QRect(0, 0, 1280, 680)

    def test_window_inside_area_is_not_moved(self):
        assert position_within(QRect(100, 20, 496, 639), self.AREA) == QPoint(100, 20)

    def test_window_hanging_below_is_moved_up(self):
        # 메인 창: y=100에 높이 639(600 + 프레임)면 1080p 150%에서 아래가 잘린다.
        assert position_within(QRect(100, 100, 496, 639), self.AREA) == QPoint(100, 41)

    def test_window_hanging_right_is_moved_left(self):
        assert position_within(QRect(1000, 20, 496, 300), self.AREA) == QPoint(784, 20)

    def test_window_larger_than_area_keeps_its_top_left_visible(self):
        # 제목 표시줄을 잡을 수 있어야 한다.
        assert position_within(QRect(50, 50, 1400, 800), self.AREA) == QPoint(0, 0)

    def test_area_on_secondary_monitor(self):
        area = QRect(1920, 0, 1280, 680)
        assert position_within(QRect(1900, 200, 500, 600), area) == QPoint(1920, 80)


def test_shown_window_is_refit_to_the_screen_it_appears_on(qapp, monkeypatch):
    """만들 때보다 작은 화면에 뜨면(다른 모니터, 배율 변경 뒤 다시 표시) 표시 직후 다시 맞춘다."""
    from PySide6.QtWidgets import QWidget

    from src.ui.widgets import window_sizing

    monkeypatch.setattr(window_sizing, "available_size", lambda _w: QSize(2560, 1400))
    window = QWidget()
    try:
        window_sizing.resize_within_screen(window, 900, 1200)
        assert window.size() == QSize(900, 1200)

        monkeypatch.setattr(window_sizing, "available_size", lambda _w: QSize(1280, 680))
        window.show()
        _pump(qapp)

        frame_extra = window.frameGeometry().size() - window.size()
        assert window.height() + frame_extra.height() <= 680
        # 테두리 크기를 아직 모르는 순간에 맞춰졌더라도 여유값만큼은 남긴다.
        assert window.height() <= 680 - FRAME_ALLOWANCE.height()
        assert window.width() == 900
    finally:
        window.close()
        window.deleteLater()


def test_shown_window_grows_until_its_page_needs_no_scrolling(qapp, monkeypatch):
    """크기 힌트가 실제 필요한 크기보다 작게 나와도, 화면에 여유가 있으면 표시 직후 스크롤을 없앤다."""
    from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

    from src.ui.widgets import window_sizing
    from src.ui.widgets.window_sizing import ScrollablePage

    monkeypatch.setattr(window_sizing, "available_size", lambda _w: QSize(2560, 1400))
    page = QWidget()
    body = QLabel("본문")
    body.setFixedSize(300, 500)
    QVBoxLayout(page).addWidget(body)
    window = QWidget()
    scroll = ScrollablePage(page)
    QVBoxLayout(window).addWidget(scroll)
    try:
        window_sizing.resize_within_screen(window, 400, 300)  # 내용보다 낮게 잡힌 창
        window.show()
        _pump(qapp)

        assert scroll.verticalScrollBar().maximum() == 0
        assert window.width() == 400
    finally:
        window.close()
        window.deleteLater()


def test_shown_window_does_not_grow_past_the_screen(qapp, monkeypatch):
    from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

    from src.ui.widgets import window_sizing
    from src.ui.widgets.window_sizing import ScrollablePage

    monkeypatch.setattr(window_sizing, "available_size", lambda _w: QSize(1280, 680))
    page = QWidget()
    body = QLabel("본문")
    body.setFixedSize(300, 900)
    QVBoxLayout(page).addWidget(body)
    window = QWidget()
    scroll = ScrollablePage(page)
    QVBoxLayout(window).addWidget(scroll)
    try:
        window_sizing.resize_within_screen(window, 400, 300)
        window.show()
        _pump(qapp)

        frame_extra = window.frameGeometry().size() - window.size()
        assert window.height() + frame_extra.height() <= 680
        assert scroll.verticalScrollBar().maximum() > 0
    finally:
        window.close()
        window.deleteLater()


def test_window_is_grown_only_on_its_first_show(qapp, monkeypatch):
    """사용자가 줄여 놓은 창을 다시 띄울 때 멋대로 키우지 않는다."""
    from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

    from src.ui.widgets import window_sizing
    from src.ui.widgets.window_sizing import ScrollablePage

    monkeypatch.setattr(window_sizing, "available_size", lambda _w: QSize(2560, 1400))
    page = QWidget()
    body = QLabel("본문")
    body.setFixedSize(300, 500)
    QVBoxLayout(page).addWidget(body)
    window = QWidget()
    scroll = ScrollablePage(page)
    QVBoxLayout(window).addWidget(scroll)
    try:
        window_sizing.resize_within_screen(window, 400, 300)
        window.show()
        _pump(qapp)
        window.resize(400, 250)  # 사용자가 줄임
        window.hide()
        window.show()
        _pump(qapp)

        assert window.height() == 250
    finally:
        window.close()
        window.deleteLater()
