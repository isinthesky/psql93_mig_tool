"""마법사 화면의 설정 박스(섹션)와 항목 타일.

현장 요청(2026-12-08): 설정 종류마다 박스로 구분해, 무엇을 정하는 자리인지 바로 알아보게 한다.
모양은 theme.py가 `role`로 정한다. 여기서는 구조만 만든다.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QCheckBox, QGroupBox, QLabel, QSizePolicy, QVBoxLayout, QWidget

from src.ui.theme import repolish


def build_section(title: str, hint: str = "") -> tuple[QGroupBox, QVBoxLayout]:
    """설정 한 종류를 담는 박스와 그 안의 세로 레이아웃을 만든다.

    Args:
        title: 박스 제목
        hint: 제목 아래 한 줄 설명. 세로 자리를 쓰므로 제목만으로 모자랄 때만 넣는다.
    """
    box = QGroupBox(title)
    box.setProperty("role", "section")
    layout = QVBoxLayout(box)
    # 안쪽 여백은 QSS padding이 정한다(제목 자리 포함). 레이아웃 여백을 또 두면 두 번 벌어진다.
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    if hint:
        label = QLabel(hint)
        label.setProperty("role", "sectionHint")
        label.setIndent(0)
        # 나란히 놓인 박스의 높이가 달라도 설명 줄이 같은 높이에 오게 한다.
        label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout.addWidget(label)
    return box, layout


def build_page() -> QWidget:
    """섹션을 담는 빈 바탕. 창 바탕이 그대로 비쳐 박스만 떠 보인다."""
    page = QWidget()
    page.setProperty("role", "page")
    return page


class OptionTile(QCheckBox):
    """테두리까지 전부 눌리는 체크박스.

    QSS로 테두리와 여백을 줘도 QCheckBox의 클릭 영역은 글자 주변뿐이다. 칸처럼 보이는데
    가장자리를 누르면 반응하지 않으므로 위젯 전체를 클릭 영역으로 쓴다.
    """

    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setProperty("role", "optionTile")
        self.setProperty("pinned", False)

    def hitButton(self, pos: QPoint) -> bool:
        return self.rect().contains(pos)

    def set_pinned(self, pinned: bool) -> None:
        """'선택돼 있지만 끌 수 없음' 표시. 비활성이어도 선택된 모양을 유지한다.

        마지막 남은 항목에만 쓴다. 재개 잠금에는 쓰지 않는다 — 재개의 실행 대상은 이 체크가
        아니라 원래 계획이라, 밝게 두면 실행 대상으로 읽힌다.
        """
        if self.property("pinned") != pinned:
            self.setProperty("pinned", pinned)
            repolish(self)
