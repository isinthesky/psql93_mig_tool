"""창 크기를 화면 가용 영역 안으로 맞춘다.

대화상자가 고정 픽셀 크기를 그대로 쓰면 화면이 작거나 배율이 높은 PC에서 맨 아래
버튼 줄이 화면 밖으로 나간다(1.2.5 마법사 1000×1200, 1920×1080에서 잘림).
Qt는 화면보다 큰 창의 위치만 옮기고 크기는 줄이지 않으므로, 크기를 정하는 쪽이
가용 영역을 확인한다. 창은 `resize()` 대신 `resize_within_screen()`을 쓴다.

크기는 두 번 맞춘다.
1. 만들 때: 테두리 크기를 아직 모르므로 `FRAME_ALLOWANCE`만큼 여유를 두고 줄인다.
2. 표시 직후(다시 표시할 때마다): 실제 테두리·제목 표시줄 크기와 실제로 뜬 화면으로 다시
   확인하고, 화면 밖으로 나간 위치도 안으로 옮긴다. 제목 표시줄이 여유보다 큰 PC(Windows
   '텍스트 크게' 설정 등)나 만들 때와 다른 모니터에 뜨는 경우를 여기서 잡는다.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, QTimer
from PySide6.QtGui import QGuiApplication, QResizeEvent, QScreen
from PySide6.QtWidgets import QFrame, QScrollArea, QWidget

# 창 테두리·타이틀바 몫(논리 픽셀). show() 전에는 실제 프레임 크기를 알 수 없어 여유를 둔다.
# 실제 값과 다르면 표시 직후 _ScreenFitGuard가 바로잡는다.
FRAME_ALLOWANCE = QSize(16, 48)


def clamp_to_available(preferred: QSize, available: QSize) -> QSize:
    """선호 크기를 가용 영역(테두리 여유 제외) 이하로 줄인다. 넘는 축만 줄어든다."""
    max_width = max(1, available.width() - FRAME_ALLOWANCE.width())
    max_height = max(1, available.height() - FRAME_ALLOWANCE.height())
    return QSize(min(preferred.width(), max_width), min(preferred.height(), max_height))


def position_within(frame: QRect, area: QRect) -> QPoint:
    """테두리를 포함한 창(frame)이 가용 영역(area) 안에 들어오는 왼쪽 위 좌표.

    이미 안에 있으면 그대로다. 창이 영역보다 크면 왼쪽 위를 영역에 맞춘다(제목 표시줄을 잡을 수 있게).
    """
    x = max(area.left(), min(frame.x(), area.x() + area.width() - frame.width()))
    y = max(area.top(), min(frame.y(), area.y() + area.height() - frame.height()))
    return QPoint(x, y)


def _target_screen(widget: QWidget) -> QScreen | None:
    """창이 뜰 화면. 이미 보이는 창은 지금 있는 화면, 아니면 부모 창의 화면(대화상자는 부모 위에 뜬다)."""
    if widget.isVisible() and widget.screen() is not None:
        return widget.screen()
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
    _ScreenFitGuard.install(widget)


_GROWN_PROPERTY = "_screenFitGrown"


def _grow_until_no_scrolling(window: QWidget, limit: QSize) -> None:
    """보이는 ScrollablePage가 스크롤 없이 다 보이도록, 화면 한도(limit) 안에서 창을 키운다.

    만들 때는 sizeHint로 크기를 잡는데, 힌트가 실제보다 작게 나오는 경우가 있다(테마 테두리를
    빼먹는 QTabWidget, 폭에 따라 높이가 달라지는 줄바꿈 문구). 표시된 뒤의 실제 스크롤 범위가
    정확한 부족분이다. 세로를 먼저 키운다: 세로 막대가 없어지면 그 폭만큼 가로 여유가 생긴다.
    """
    for vertical in (True, False):
        deficit = 0
        for page in window.findChildren(ScrollablePage):
            if page.isVisible():
                bar = page.verticalScrollBar() if vertical else page.horizontalScrollBar()
                deficit = max(deficit, bar.maximum())
        if deficit <= 0:
            continue
        grown = window.size() + (QSize(0, deficit) if vertical else QSize(deficit, 0))
        grown = grown.boundedTo(limit).expandedTo(window.size())
        if grown != window.size():
            window.resize(grown)


def _fit_shown_window(window: QWidget) -> None:
    """표시된 창을 실제 테두리 크기와 실제 화면 기준으로 다시 맞춘다.

    처음 표시될 때만: 여유가 있으면 스크롤이 없어질 만큼 키운다.
    표시될 때마다: 화면보다 크면 줄이고, 화면 밖으로 나갔으면 안으로 옮긴다.
    """
    if not window.isVisible() or window.isMaximized() or window.isFullScreen():
        return
    available = available_size(window)
    if available is None:
        return

    # 실제 테두리와 여유값 중 큰 쪽을 뺀다. 표시 직후에는 테두리 크기가 아직 0으로 보고되는
    # 순간이 있어(macOS에서 간헐적으로 확인), 실제 값만 믿으면 화면 끝까지 허용하게 된다.
    frame_extra = (window.frameGeometry().size() - window.size()).expandedTo(FRAME_ALLOWANCE)
    limit = QSize(
        max(1, available.width() - frame_extra.width()),
        max(1, available.height() - frame_extra.height()),
    )

    if not window.property(_GROWN_PROPERTY):
        # 파이썬 속성이 아니라 Qt 프로퍼티에 적는다. 다시 띄울 때는 사용자가 정한 크기를 존중한다.
        window.setProperty(_GROWN_PROPERTY, True)
        _grow_until_no_scrolling(window, limit)

    fitted = window.size().boundedTo(limit)
    if fitted != window.size():
        # 레이아웃 최소 크기보다 작게는 줄지 않는다. 그 아래로 내려가야 하는 창은
        # 내용을 ScrollablePage로 감싸 최소 크기를 줄여야 한다.
        window.resize(fitted)

    screen = _target_screen(window)
    if screen is None:
        return
    frame = window.frameGeometry()
    position = position_within(frame, screen.availableGeometry())
    if position != frame.topLeft():
        window.move(position)


class _ScreenFitGuard(QObject):
    """창이 표시될 때마다 _fit_shown_window를 한 번 부른다.

    표시 이벤트 안에서는 테두리 크기가 아직 확정되지 않았을 수 있어 이벤트 루프로 한 번 미룬다.
    창의 자식 객체라 창이 없어지면 함께 없어진다.
    """

    def __init__(self, window: QWidget):
        super().__init__(window)
        window.installEventFilter(self)

    @classmethod
    def install(cls, window: QWidget) -> None:
        if window.isWindow() and not any(isinstance(c, cls) for c in window.children()):
            cls(window)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # 창 하나에만 설치하므로 watched는 그 창이다. 파이썬 속성에 창을 따로 붙들지 않는다
        # (창이 정리되는 도중에도 이벤트가 들어온다).
        if event.type() == QEvent.Type.Show:
            QTimer.singleShot(0, self._fit)
        return False

    def _fit(self) -> None:
        window = self.parent()
        if isinstance(window, QWidget):
            _fit_shown_window(window)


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
        # QScrollArea는 레이아웃 없는 위젯의 height-for-width를 크기 정책에서 읽는다.
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def minimumSizeHint(self) -> QSize:
        return _minimum_size_of(self._page)

    def sizeHint(self) -> QSize:
        return self._page.sizeHint()

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        """이 폭에서 내용이 잘리지 않는 가장 작은 높이.

        레이아웃의 선호 높이(heightForWidth)가 아니라 최소 높이(minimumHeightForWidth)를 낸다.
        선호 높이를 내면 목록·로그 창의 넉넉한 기본 높이까지 요구해 필요 없는 스크롤이 생긴다.
        줄바꿈 문구가 있는 페이지는 폭이 좁아지면 이 값이 minimumSizeHint보다 커진다.
        """
        minimum = _minimum_size_of(self._page).height()
        layout = self._page.layout()
        if layout is not None and layout.hasHeightForWidth():
            return max(minimum, layout.minimumHeightForWidth(width))
        return minimum

    def event(self, event: QEvent) -> bool:
        # 페이지의 내용이 바뀌면(문구가 나타나거나 사라지면) Qt는 레이아웃 없는 부모인 이 틀에
        # LayoutRequest를 보내고 거기서 끝난다. 스크롤 영역까지 올려 보내야 스크롤 범위와
        # 페이지 크기가 새 최소 크기를 따라간다.
        if event.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
        return super().event(event)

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
