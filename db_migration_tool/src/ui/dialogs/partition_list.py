"""두 마법사가 공유하는 파티션 목록 — 그리기·이름 필터·일괄 선택·합계.

목록의 규칙은 한 곳에 둔다. 예전에는 두 마법사가 같은 코드를 각자 들고 있어서
한쪽만 고치면 다른 쪽이 어긋났다(필터 밖 선택 표시, 추정치 합계 표기).

쓰는 쪽(QDialog)이 갖춰야 하는 것
- 위젯: `partition_list`(QListWidget), `partition_filter`(QLineEdit),
  `partition_count_label` / `partition_selected_label` / `partition_rows_label`(QLabel)
- 상태: `discovered_partitions: list[PartitionSummary]`
- 연결: `partition_list.itemChanged.connect(self._on_partition_item_changed)`
- 메서드: `_fill_partition_items(muted)` — 항목을 실제로 만든다(창마다 표시가 다르다),
  `_is_completed_like(name)` — 이미 끝난 것으로 볼 파티션인가,
  `_update_nav_state()` — 선택이 바뀌면 이동 버튼을 다시 정한다

항목의 `UserRole` 데이터가 파티션 이름이다. 이름이 없는 항목(안내 줄)은 선택 대상이 아니다.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QLabel, QLineEdit, QListWidget, QListWidgetItem

from src.core.table_types import TableType
from src.ui.dialogs.scan_host import PARTITION_DISPLAY_LIMIT, format_row_count
from src.ui.theme import TEXT_MUTED


@dataclass
class PartitionSummary:
    table_name: str
    row_count: int
    table_type: TableType
    # PostgreSQL 소스의 행 수는 플래너 통계에서 온 추정치다.
    # 아카이브 소스(파일 → DB)는 내보낼 때 실제로 센 값이라 정확하다.
    row_count_estimated: bool = False


class PartitionListMixin:
    """파티션 목록의 표시와 선택."""

    # 쓰는 쪽이 만든다(모듈 설명 참고). 값 없이 형만 적어 둔다.
    partition_list: QListWidget
    partition_filter: QLineEdit
    partition_count_label: QLabel
    partition_selected_label: QLabel
    partition_rows_label: QLabel
    discovered_partitions: list[PartitionSummary]

    def _fill_partition_items(self, muted: QColor) -> None:
        """목록 항목을 만든다. 쓰는 쪽에서 구현한다."""
        raise NotImplementedError

    def _is_completed_like(self, table_name: str) -> bool:
        """이미 끝난 것으로 보고 기본 선택에서 뺄 파티션인가. 쓰는 쪽에서 구현한다."""
        raise NotImplementedError

    def _update_nav_state(self) -> None:
        """선택이 바뀌면 이동 버튼을 다시 정한다. 쓰는 쪽에서 구현한다."""
        raise NotImplementedError

    def _on_partition_item_changed(self, _item: QListWidgetItem) -> None:
        """체크가 바뀌면 합계와 이동 버튼을 다시 정한다(`partition_list.itemChanged`에 연결)."""
        self._update_counts()
        self._update_nav_state()

    def _render_partition_list(self) -> None:
        self.partition_list.clear()
        muted = QColor(TEXT_MUTED)

        # addItem마다 itemChanged가 튀면 항목 수의 제곱만큼 갱신이 돈다.
        # 수천 개를 그릴 때 창이 멈추는 원인이므로 그리는 동안은 막아둔다.
        self.partition_list.blockSignals(True)
        try:
            self._fill_partition_items(muted)
        finally:
            self.partition_list.blockSignals(False)

        self._apply_partition_filter(self.partition_filter.text())

    def _apply_partition_filter(self, text: str) -> None:
        """이름으로 목록을 거른다. 선택 상태는 건드리지 않는다."""
        needle = (text or "").strip().lower()
        for i in range(self.partition_list.count()):
            item = self.partition_list.item(i)
            name = item.data(Qt.ItemDataRole.UserRole)
            if not name:
                continue
            item.setHidden(bool(needle) and needle not in str(name).lower())
        self._update_counts()

    def _visible_partition_items(self) -> Iterator[QListWidgetItem]:
        for i in range(self.partition_list.count()):
            item = self.partition_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) and not item.isHidden():
                yield item

    def _bulk_check(self, checked: bool) -> None:
        # 거른 상태에서는 '보이는 것'에만 적용한다(안 보이는 걸 몰래 바꾸지 않는다).
        for item in self._visible_partition_items():
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self._update_counts()
        self._update_nav_state()

    def _select_excluding_completed(self) -> None:
        for item in self._visible_partition_items():
            name = item.data(Qt.ItemDataRole.UserRole)
            item.setCheckState(
                Qt.CheckState.Unchecked if self._is_completed_like(name) else Qt.CheckState.Checked
            )
        self._update_counts()
        self._update_nav_state()

    def get_selected_partition_names(self) -> list[str]:
        selected: list[str] = []
        for i in range(self.partition_list.count()):
            item = self.partition_list.item(i)
            name = item.data(Qt.ItemDataRole.UserRole)
            if not name:
                continue
            if item.checkState() == Qt.CheckState.Checked:
                selected.append(str(name))
        return selected

    def _update_counts(self) -> None:
        total = len(self.discovered_partitions)
        visible = 0
        selected_names: set[str] = set()
        hidden_selected = 0

        for i in range(self.partition_list.count()):
            item = self.partition_list.item(i)
            name = item.data(Qt.ItemDataRole.UserRole)
            if not name:
                continue
            hidden = item.isHidden()
            if not hidden:
                visible += 1
            if item.checkState() == Qt.CheckState.Checked:
                selected_names.add(str(name))
                if hidden:
                    hidden_selected += 1

        selected_rows, rows_estimated = self._row_total(selected_names)

        if visible != min(total, PARTITION_DISPLAY_LIMIT):
            self.partition_count_label.setText(f"표시 {visible}개 / 총 {total}개")
        else:
            self.partition_count_label.setText(f"총 {total}개")

        # 걸러서 안 보이는 항목도 체크되어 있으면 실행 대상이다. 숨기지 않고 말한다.
        selected_text = f"선택 {len(selected_names)}개"
        if hidden_selected:
            selected_text += f" (필터 밖 {hidden_selected}개 포함)"
        self.partition_selected_label.setText(selected_text)
        self.partition_selected_label.setToolTip(
            "필터는 보기만 거릅니다. 체크된 항목은 걸러져 보이지 않아도 실행 대상입니다."
            if hidden_selected
            else ""
        )
        # 총합보다 '지금 실행하면 옮겨질 양'이 결정에 필요한 숫자다.
        self.partition_rows_label.setText(f"선택 {format_row_count(selected_rows, rows_estimated)}")

    def _row_total(self, names: Iterable[str]) -> tuple[int, bool]:
        """선택분의 행 수 합계와, 그 합계가 추정치를 포함하는지 돌려준다.

        하나라도 추정치가 섞이면 합계도 추정치다. 정확한 값처럼 보이면
        사용자가 그 숫자로 용량이나 시간을 계산한다.
        """
        wanted = set(names)
        picked = [s for s in self.discovered_partitions if s.table_name in wanted]
        total = sum(s.row_count for s in picked)
        return total, any(s.row_count_estimated for s in picked)
