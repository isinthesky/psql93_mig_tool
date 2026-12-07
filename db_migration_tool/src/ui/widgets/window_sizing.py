"""창 크기를 화면 가용 영역 안으로 맞춘다.

대화상자가 고정 픽셀 크기를 그대로 쓰면 화면이 작거나 배율이 높은 PC에서 맨 아래
버튼 줄이 화면 밖으로 나간다(1.2.5 마법사 1000×1200, 1920×1080에서 잘림).
Qt는 화면보다 큰 창의 위치만 옮기고 크기는 줄이지 않으므로, 크기를 정하는 쪽이
가용 영역을 확인한다. 대화상자는 `resize()` 대신 `resize_within_screen()`을 쓴다.
"""

from __future__ import annotations

from PySide6.QtCore import QSize
from PySide6.QtGui import QGuiApplication, QResizeEvent, QScreen
from PySide6.QtWidgets import QFrame, QScrollArea, QWidget

# 창 테두리·타이틀바 몫. show() 전에는 실제 프레임 크기를 알 수 없어 여유를 둔다.
FRAME_ALLOWANCE = QSize(16, 48)


def clamp_to_available(preferred: QSize, available: QSize) -> QSize:
    """선호 크기를 가용 영역(테두리 여유 제외) 이하로 줄인다. 넘는 축만 줄어든다."""
    max_width = max(1, available.width() - FRAME_ALLOWANCE.width())
    max_height = max(1, available.height() - FRAME_ALLOWANCE.height())
    return QSize(min(preferred.width(), max_width), min(preferred.height(), max_height))


def _target_screen(widget: QWidget) -> QScreen | None:
    """창이 뜰 화면. 부모 창이 있으면 그 화면(대화상자는 부모 위에 뜬다)."""
    parent = widget.parentWidget()
    if parent is not None and parent.screen() is not None:
        return parent.screen()
    return widget.screen() or QGuiApplication.primaryScreen()


def available_size(widget: QWidget) -> QSize | None:
    """창이 뜰 화면의 가용 크기(작업 표시줄 제외). 화면을 알 수 없으면 None."""
    screen = _target_screen(widget)
    return None if screen is None else screen.availableGeometry().size()


def resize_within_screen(
    widget: QWidget, width: int, height: int, *, fit_content: bool = False
) -> None:
    """`widget.resize(width, height)`와 같되 화면 가용 영역을 넘지 않는다.

    fit_content=True면 선호 크기가 내용(sizeHint)보다 작을 때 내용 크기까지 키운다.
    ScrollablePage를 쓰는 창은 최소 크기가 작아져 Qt가 알아서 키워 주지 않으므로,
    화면이 허락하는 한 스크롤 없이 보이도록 UI를 다 만든 뒤에 이 옵션으로 부른다.
    """
    preferred = QSize(width, height)
    if fit_content:
        preferred = preferred.expandedTo(widget.sizeHint())
    available = available_size(widget)
    widget.resize(preferred if available is None else clamp_to_available(preferred, available))


def _minimum_size_of(page: QWidget) -> QSize:
    """페이지가 줄어들 수 있는 가장 작은 크기. 레이아웃이 요구하는 값과 setMinimumSize 중 큰 쪽."""
    return page.minimumSizeHint().expandedTo(page.minimumSize())


class _PageHolder(QWidget):
    """페이지를 꽉 채워 담는 틀.

    레이아웃 없이 직접 크기를 맞춘다. QScrollArea는 안쪽 위젯의 레이아웃이 height-for-width
    (줄바꿈 라벨 등)이면 그 높이 아래로는 줄이지 않고 바로 스크롤한다. 일반 레이아웃은 최소
    크기까지 줄여 주므로, 스크롤을 넣기 전과 같은 크기에서는 스크롤이 생기지 않게 한다.
    """

    def __init__(self, page: QWidget):
        super().__init__()
        self._page = page
        page.setParent(self)

    def minimumSizeHint(self) -> QSize:
        return _minimum_size_of(self._page)

    def sizeHint(self) -> QSize:
        return self._page.sizeHint()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._page.setGeometry(self.rect())


class ScrollablePage(QScrollArea):
    """페이지 하나를 감싸, 창이 페이지의 최소 크기보다 작을 때만 스크롤한다.

    마법사는 단계 페이지마다 이것으로 감싸 QStackedWidget에 넣는다. 단계 표시, 맨 아래 이동
    버튼 줄, 실행 페이지의 시작·취소 버튼 줄은 스크롤 밖에 두어 화면이 작아도 항상 보이게 한다.

    스택 전체를 스크롤 영역 하나로 감싸지 않는 이유: QStackedLayout이 보이지 않는 페이지까지
    포함해 가장 큰 높이를 요구하므로, 작은 페이지에서도 빈 스크롤이 생긴다.
    """

    def __init__(self, page: QWidget, parent: QWidget | None = None):
        super().__init__(parent)
        self._page = page
        # 테두리·여백·배경은 theme.py가 이 이름으로 없앤다(qdarkstyle 기본값은 테두리+여백 3px).
        self.setObjectName("pageScroll")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidget(_PageHolder(page))

    def sizeHint(self) -> QSize:
        # QScrollArea 기본 sizeHint는 글꼴 기준 상한(약 36×24글자)으로 잘려 페이지 크기를 반영하지
        # 못한다. 페이지가 스크롤 없이 들어가는 가장 작은 크기를 내서, 창의 sizeHint가 스크롤을
        # 넣기 전의 최소 크기와 같아지게 한다. 줄어들 수 있는 최소 크기(minimumSizeHint)는 그대로 작다.
        #
        # 폭에는 세로 스크롤 막대 자리를 더한다. 화면이 낮아 세로 막대가 생기면 그만큼 내용 폭이
        # 줄어드는데, 자리를 잡아 두지 않으면 페이지가 창 폭에 딱 맞을 때 가로 스크롤까지 생긴다.
        frame = 2 * self.frameWidth()
        bar = self.verticalScrollBar().sizeHint().width()
        return _minimum_size_of(self._page) + QSize(frame + bar, frame)
