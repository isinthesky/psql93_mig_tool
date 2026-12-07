"""창 크기를 화면 가용 영역에 맞추는 규칙 테스트

1.2.5에서 마법사 높이를 1200으로 키운 뒤 1920×1080 화면에서 맨 아래 버튼 줄
(닫기 … 이전 다음, 시작)이 화면 밖으로 나갔다. 선호 크기는 그대로 두되 화면보다
커지지 않게 한다.
"""

import pytest
from PySide6.QtCore import QSize

from src.ui.widgets.window_sizing import FRAME_ALLOWANCE, clamp_to_available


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
