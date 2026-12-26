"""
메인 윈도우 UI
"""

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent
from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStatusBar,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from src.models.history import endpoint_fingerprint
from src.ui.dialogs.connection_dialog import ConnectionDialog
from src.ui.dialogs.file_archive_migration_dialog import FileArchiveMigrationDialog
from src.ui.dialogs.history_dialog import HistoryDialog
from src.ui.dialogs.log_viewer_dialog import LogViewerDialog
from src.ui.dialogs.migration_wizard_dialog import MigrationWizardDialog
from src.ui.viewmodels.main_viewmodel import MainViewModel
from src.ui.widgets.window_sizing import resize_within_screen


class MainWindow(QMainWindow):
    """메인 윈도우 클래스 (MVVM 패턴 적용)"""

    def __init__(self):
        super().__init__()

        # ViewModel 초기화
        self.vm = MainViewModel()

        # UI 상태
        self.log_viewer_dialog = None
        self.history_dialog = None

        # 라이선스 상태 (main.py에서 set_license_state로 주입).
        # None 이면 확인 전 — 확인 전에는 아무것도 막지 않는다.
        self.license_state = None

        # 트레이 아이콘 관련
        self.tray_icon = None  # TrayIconManager 인스턴스 (main.py에서 설정)
        # 앱 종료 조정자(감사 M-13, main.py에서 설정). 트레이가 없을 때 창 닫기가 이것을 거친다.
        self.shutdown_coordinator = None
        self.minimize_to_tray = True  # 트레이 최소화 활성화 (설정으로 관리 가능)
        self.first_minimize = True  # 첫 최소화 여부

        # UI 구성
        self.setup_ui()
        self.bind_viewmodel()

        # 초기 데이터 로드
        self.vm.initialize()
        self.refresh_ui_from_vm()

    def setup_ui(self):
        """UI 초기화"""
        self.setWindowTitle("DB 마이그레이션 도구")
        # 위치는 표시 직후 화면 안으로 보정된다(1080p 150%에서 y=100 + 높이 600은 아래가 잘린다).
        resize_within_screen(self, 480, 600)
        self.move(100, 100)

        # 중앙 위젯
        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        # 메인 레이아웃
        main_layout = QHBoxLayout(central_widget)
        main_layout.addWidget(self.create_profile_panel())

        # 툴바 생성
        self.create_toolbar()

        # 상태바 생성
        self.create_statusbar()

    def create_toolbar(self):
        """툴바 생성"""
        toolbar = QToolBar("메인 툴바")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        # 새 연결 액션
        new_connection_action = QAction("새 연결", self)
        new_connection_action.setShortcut("Ctrl+N")
        new_connection_action.setStatusTip("새 연결 프로필을 만듭니다.")
        new_connection_action.setToolTip("새 연결 프로필 만들기 (Ctrl+N)")
        new_connection_action.triggered.connect(self.new_connection)
        toolbar.addAction(new_connection_action)

        # 편집 액션
        edit_action = QAction("편집", self)
        edit_action.setShortcut("Ctrl+E")
        edit_action.setStatusTip("선택한 연결 프로필을 편집합니다.")
        edit_action.setToolTip("선택한 연결 프로필 편집 (Ctrl+E)")
        edit_action.triggered.connect(self.edit_connection)
        toolbar.addAction(edit_action)

        # 삭제 액션
        delete_action = QAction("삭제", self)
        delete_action.setShortcut("Delete")
        delete_action.setStatusTip(
            "선택한 연결 프로필을 삭제합니다. 작업 이력은 삭제하지 않습니다."
        )
        delete_action.setToolTip("선택한 연결 프로필 삭제 (작업 이력 삭제 아님)")
        delete_action.triggered.connect(self.delete_connection)
        toolbar.addAction(delete_action)

        toolbar.addSeparator()

        # 마이그레이션 작업 설정 액션
        self.migrate_action = QAction("마이그레이션 작업 설정", self)
        self.migrate_action.setShortcut("F5")
        self.migrate_action.setStatusTip(
            "선택한 프로필로 마이그레이션 범위와 실행 옵션을 설정합니다."
        )
        self.migrate_action.setToolTip("프로필을 선택한 뒤 마이그레이션 작업을 설정합니다. (F5)")
        self.migrate_action.triggered.connect(self.start_migration)
        toolbar.addAction(self.migrate_action)

        toolbar.addSeparator()

        # 작업 이력 액션
        history_action = QAction("작업 이력", self)
        history_action.setShortcut("Ctrl+H")
        history_action.setStatusTip("마이그레이션 실행 이력을 확인합니다.")
        history_action.setToolTip("작업 이력 보기 (Ctrl+H)")
        history_action.triggered.connect(self.show_history_dialog)
        toolbar.addAction(history_action)

        # 로그 뷰어 액션
        log_viewer_action = QAction("로그 뷰어", self)
        log_viewer_action.setShortcut("Ctrl+L")
        log_viewer_action.setStatusTip("애플리케이션 로그를 확인합니다.")
        log_viewer_action.setToolTip("로그 뷰어 열기 (Ctrl+L)")
        log_viewer_action.triggered.connect(self.show_log_viewer)
        toolbar.addAction(log_viewer_action)

        toolbar.addSeparator()

        # 라이선스 액션 — 정상·만료 임박 상태에서도 갱신 키를 등록할 수 있게 한다.
        # (등록 창이 제한 상태에서만 열리면 만료 전 갱신 경로가 없다.)
        license_action = QAction("라이선스", self)
        license_action.setStatusTip("라이선스 상태를 확인하고 새 키(갱신 키)를 등록합니다.")
        license_action.setToolTip("라이선스 상태 확인·키 등록")
        license_action.triggered.connect(self.show_license_dialog)
        toolbar.addAction(license_action)

    def create_statusbar(self):
        """상태바 생성"""
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("준비")

    def create_profile_panel(self):
        """연결 프로필 패널 생성"""
        group = QGroupBox("연결 프로필")
        layout = QVBoxLayout()

        # 프로필 목록
        self.profile_list = QListWidget()
        self.profile_list.itemSelectionChanged.connect(self.on_profile_selected)
        self.profile_list.itemDoubleClicked.connect(self.edit_connection)
        layout.addWidget(self.profile_list)

        # 버튼 레이아웃
        button_layout = QHBoxLayout()

        # 색/크기는 전역 테마(src/ui/theme.py)에서 objectName·variant로 받는다.
        self.new_btn = QPushButton("새 연결")
        self.new_btn.setObjectName("newProfileButton")
        self.new_btn.setToolTip("새 연결 프로필을 만듭니다.")
        self.new_btn.clicked.connect(self.new_connection)
        button_layout.addWidget(self.new_btn)

        self.edit_btn = QPushButton("편집")
        self.edit_btn.setToolTip("연결 프로필을 선택하면 편집할 수 있습니다.")
        self.edit_btn.clicked.connect(self.edit_connection)
        self.edit_btn.setEnabled(False)
        button_layout.addWidget(self.edit_btn)

        self.delete_btn = QPushButton("삭제")
        self.delete_btn.setObjectName("dangerAction")
        self.delete_btn.setToolTip(
            "연결 프로필을 선택하면 삭제할 수 있습니다. 작업 이력은 삭제하지 않습니다."
        )
        self.delete_btn.clicked.connect(self.delete_connection)
        self.delete_btn.setEnabled(False)
        button_layout.addWidget(self.delete_btn)

        layout.addLayout(button_layout)

        # 마이그레이션 작업 설정 버튼
        self.migrate_btn = QPushButton("마이그레이션 작업 설정")
        self.migrate_btn.setObjectName("migrationButton")
        self.migrate_btn.setToolTip(
            "연결 프로필을 선택하면 마이그레이션 작업을 설정할 수 있습니다."
        )
        self.migrate_btn.clicked.connect(self.start_migration)
        self.migrate_btn.setEnabled(False)
        layout.addWidget(self.migrate_btn)

        for btn in (self.new_btn, self.edit_btn, self.delete_btn, self.migrate_btn):
            btn.setProperty("variant", "large")

        group.setLayout(layout)
        return group

    def bind_viewmodel(self):
        """ViewModel 시그널 바인딩"""
        # ViewModel → UI 시그널
        self.vm.profiles_changed.connect(self.update_profile_list)
        self.vm.current_profile_changed.connect(self.update_profile_selection)
        self.vm.error_occurred.connect(self.show_error)
        self.vm.message_sent.connect(self.show_message)
        self.vm.key_problem.connect(self.on_key_problem)

        # UI → ViewModel 시그널
        self.profile_list.itemSelectionChanged.connect(self.on_profile_selected)

    def _migration_mode_text(self, profile) -> str:
        if not profile:
            return "마이그레이션 작업 설정"
        mode = profile.migration_mode
        return {
            "postgres_to_postgres": "DB → DB 마이그레이션",
            "postgres_to_file": "DB → 파일 아카이브 내보내기",
            "file_to_postgres": "파일 아카이브 → DB 가져오기",
        }.get(mode, "마이그레이션 작업 설정")

    def _endpoint_summary(self, profile) -> str:
        if not profile:
            return ""
        source = "PostgreSQL" if profile.source_kind == "postgres" else "File Archive"
        target = "PostgreSQL" if profile.target_kind == "postgres" else "File Archive"
        return f"{source} → {target}"

    def refresh_ui_from_vm(self):
        """ViewModel 상태를 기반으로 UI 초기화"""
        has_profile = self.vm.current_profile is not None
        self.edit_btn.setEnabled(has_profile)
        self.delete_btn.setEnabled(has_profile)
        self.migrate_btn.setEnabled(has_profile)
        label = self._migration_mode_text(self.vm.current_profile)
        self.migrate_btn.setText(label)
        default_migrate_tip = "연결 프로필을 선택하면 마이그레이션 작업을 설정할 수 있습니다."
        self.migrate_btn.setToolTip(default_migrate_tip)
        self.edit_btn.setToolTip("연결 프로필을 선택하면 편집할 수 있습니다.")
        self.delete_btn.setToolTip(
            "연결 프로필을 선택하면 삭제할 수 있습니다. 작업 이력은 삭제하지 않습니다."
        )
        if hasattr(self, "migrate_action"):
            self.migrate_action.setText(label)
            self.migrate_action.setToolTip(default_migrate_tip)

    def update_profile_list(self, profiles):
        """프로필 목록 UI 업데이트"""
        self.profile_list.clear()

        if not profiles:
            # 빈 목록은 막다른 화면이 아니라 다음 할 일을 알려주는 자리다.
            empty = QListWidgetItem("연결 프로필이 없습니다. ‘새 연결’로 시작하세요.")
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.profile_list.addItem(empty)
            return

        for profile in profiles:
            if getattr(profile, "locked", False) is True:
                # 현재 키로 풀 수 없는 프로필: 이름만 보이고, 편집(재입력)·삭제만 할 수 있다.
                item = QListWidgetItem(f"[잠김] {profile.name}")
                item.setToolTip(
                    f"프로필: {profile.name}\n"
                    f"잠김: {profile.lock_reason}\n"
                    "편집에서 연결 정보를 다시 입력하거나 프로필을 삭제하십시오."
                )
                item.setData(Qt.ItemDataRole.UserRole, profile.id)
                self.profile_list.addItem(item)
                continue
            summary = self._endpoint_summary(profile)
            item = QListWidgetItem(f"{profile.name}  [{summary}]")
            item.setToolTip(
                f"프로필: {profile.name}\n"
                f"마이그레이션 경로: {summary}\n"
                f"실행 동작: {self._migration_mode_text(profile)}"
            )
            item.setData(Qt.ItemDataRole.UserRole, profile.id)
            self.profile_list.addItem(item)

    def update_profile_selection(self, profile):
        """프로필 선택 UI 업데이트"""
        has_profile = profile is not None
        locked = has_profile and getattr(profile, "locked", False) is True
        self.edit_btn.setEnabled(has_profile)
        self.delete_btn.setEnabled(has_profile)
        self.migrate_btn.setEnabled(has_profile and not locked)

        label = self._migration_mode_text(profile)
        self.migrate_btn.setText(label)
        default_migrate_tip = "연결 프로필을 선택하면 마이그레이션 작업을 설정할 수 있습니다."
        if has_profile:
            migrate_tip = f"선택한 프로필 '{profile.name}'로 {label}을 시작합니다."
            self.edit_btn.setToolTip(f"선택한 프로필 '{profile.name}'의 연결 정보를 편집합니다.")
            self.delete_btn.setToolTip(
                f"선택한 프로필 '{profile.name}'을 삭제합니다. 작업 이력은 삭제하지 않습니다."
            )
        else:
            migrate_tip = default_migrate_tip
            self.edit_btn.setToolTip("연결 프로필을 선택하면 편집할 수 있습니다.")
            self.delete_btn.setToolTip(
                "연결 프로필을 선택하면 삭제할 수 있습니다. 작업 이력은 삭제하지 않습니다."
            )
        if locked:
            migrate_tip = (
                f"잠긴 프로필 '{profile.name}'입니다. 편집에서 연결 정보를 다시 입력하면 "
                "사용할 수 있습니다."
            )
        self.migrate_btn.setToolTip(migrate_tip)
        if hasattr(self, "migrate_action"):
            self.migrate_action.setText(label)
            self.migrate_action.setToolTip(migrate_tip)

        if locked:
            self.status_bar.showMessage(
                f"잠긴 프로필 선택됨: {profile.name} · 연결 정보를 다시 입력하거나 삭제하십시오"
            )
        elif has_profile:
            self.status_bar.showMessage(
                f"프로필 선택됨: {profile.name} · {self._endpoint_summary(profile)}"
            )
        else:
            self.status_bar.showMessage("준비")

    def show_error(self, message):
        """오류 메시지 표시"""
        QMessageBox.critical(self, "오류", message)

    def on_key_problem(self, message: str) -> None:
        """암호화 키를 쓸 수 없을 때 명시적인 재설정 경로를 한 번 제안한다."""
        if getattr(self, "_key_problem_prompted", False) is True:
            return
        self._key_problem_prompted = True
        if self._confirm_key_reset(message):
            self.vm.reset_encryption_key()

    def _confirm_key_reset(self, message: str) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("프로필 암호화 키를 사용할 수 없음")
        box.setText(
            "저장된 연결 프로필의 암호화 키를 이 PC·사용자 계정에서 열 수 없습니다.\n\n"
            f"{message}\n\n"
            "다른 PC나 사용자 계정에서 옮겨 왔거나 Windows 사용자 프로필이 재설정되면 "
            "생깁니다. 원래 PC에서는 계속 열 수 있습니다."
        )
        box.setInformativeText(
            "'키 재설정'을 누르면 새 키를 만듭니다. 기존 프로필은 이름만 남은 잠긴 상태가 "
            "되어 연결 정보를 다시 입력하거나 삭제할 수 있습니다. 작업 이력은 유지되고, "
            "옛 키 파일은 지우지 않고 보관합니다."
        )
        reset_btn = box.addButton("키 재설정", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("나중에", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is reset_btn

    def show_message(self, title, message):
        """일반 메시지 표시"""
        self.status_bar.showMessage(message)

    def on_profile_selected(self):
        """프로필 선택 이벤트 (ViewModel로 위임)"""
        selected_items = self.profile_list.selectedItems()
        if selected_items:
            profile_id = selected_items[0].data(Qt.ItemDataRole.UserRole)
            self.vm.select_profile(profile_id)
        else:
            self.vm.select_profile(None)  # 선택 해제 시 None 전달

    def new_connection(self):
        """새 연결 생성 (ViewModel로 위임)"""
        # 새 프로필은 새 마이그레이션을 벌이기 위한 것이므로 제한 모드에서 막는다.
        # 기존 프로필 '편집'은 막지 않는다 — DB 암호가 바뀐 채 중단된 작업을
        # 재개하려면 연결 정보를 고칠 수 있어야 한다(재개 경로 보장).
        if self.license_state is not None and self.license_state.is_restricted:
            self._explain_restricted_mode("새 연결 프로필을 만들 수 없습니다.")
            return

        dialog = ConnectionDialog(self)
        if dialog.exec():
            profile_data = dialog.get_profile_data()
            self.vm.create_profile(profile_data)

    def edit_connection(self):
        """연결 편집 (ViewModel로 위임)"""
        profile = self.vm.current_profile
        # 저장 전 프로필은 id가 없어 갱신 대상이 될 수 없다.
        if profile is None or profile.id is None:
            return

        dialog = ConnectionDialog(self, profile)
        if dialog.exec():
            profile_data = dialog.get_profile_data()
            if not self._confirm_identity_change(profile, profile_data):
                return
            self.vm.update_profile(profile.id, profile_data)

    def _confirm_identity_change(self, profile, profile_data) -> bool:
        """미완료 작업이 있는 프로필의 원본·대상을 바꾸려 하면 미리 알린다.

        이력은 만들어질 때의 endpoint에 묶여 있으므로(H-08) 바꾸고 나면 그 작업은 재개가
        거부된다. 비밀번호·SSL만 바꾸는 것은 identity가 아니므로 묻지 않는다.
        """
        before = self._recorded_endpoint_fingerprints(profile)
        changed = before is None or before != (
            endpoint_fingerprint(profile_data.get("source_config")),
            endpoint_fingerprint(profile_data.get("target_config")),
        )
        if not changed:
            return True
        try:
            unfinished = self.vm.history_manager.count_incomplete_histories(profile.id)
        except Exception:
            unfinished = 1  # 판정을 못 하면 있다고 보고 묻는다
        if not unfinished:
            return True
        reply = QMessageBox.question(
            self,
            "연결 정보 변경",
            f"'{profile.name}' 프로필에 끝나지 않은 작업이 있습니다.\n\n"
            "원본·대상 연결(host·port·database·user 또는 경로)을 바꾸면 그 작업은 "
            "이어서 진행할 수 없습니다(다른 대상으로 흩어지는 것을 막기 위해 거부됩니다).\n"
            "비밀번호만 바꾸는 경우에는 재개할 수 있습니다.\n\n그래도 저장할까요?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _recorded_endpoint_fingerprints(self, profile) -> tuple[str, str] | None:
        """편집 전 endpoint 지문(원본, 대상). 알 수 없으면 None(=변경으로 보고 묻는다).

        잠긴 프로필(키를 쓸 수 없어 복호화하지 못한 행)은 설정이 기본값이라 비교 기준이
        될 수 없다. 이때는 미완료 이력에 기록된 지문(H-08)을 기준으로 삼는다. 이력이 없거나
        legacy라 지문이 없으면 None을 돌려주고, 경고 여부는 뒤의 미완료 작업 수 확인이 정한다.
        """
        if not getattr(profile, "locked", False):
            return (
                endpoint_fingerprint(profile.source_config),
                endpoint_fingerprint(profile.target_config),
            )
        try:
            history = self.vm.history_manager.get_incomplete_history(profile.id)
        except Exception:
            return None
        if history is None:
            return None
        if not history.source_fingerprint or not history.target_fingerprint:
            return None  # legacy 이력: 기록된 지문이 없다
        return (history.source_fingerprint, history.target_fingerprint)

    def delete_connection(self):
        """연결 삭제 (ViewModel로 위임)

        미완료(running/failed/partial) 작업이 있는 프로필은 그대로 지우지 않는다(M-12).
        지우면 이력·체크포인트가 어떤 화면에서도 재개할 수 없는 orphan이 된다.
        사용자가 명시적으로 폐기를 고른 경우에만 미완료 작업을 폐기(취소)한 뒤 삭제한다.
        """
        profile = self.vm.current_profile
        if profile is None or profile.id is None:
            return

        try:
            unfinished = self.vm.history_manager.count_incomplete_histories(profile.id)
        except Exception as exc:
            # 판정을 못 하면 지우지 않는다. 재개 게이트와 반대로 여기서는 막는 쪽이 안전하다.
            QMessageBox.critical(
                self,
                "연결 프로필 삭제",
                f"미완료 작업 여부를 확인하지 못해 삭제하지 않았습니다.\n\n{exc}",
            )
            return

        if unfinished:
            self._delete_with_unfinished_work(profile, unfinished)
            return

        # 무엇을 지우는지, 무엇이 남는지를 확인 창에서 그대로 말한다.
        reply = QMessageBox.question(
            self,
            "연결 프로필 삭제",
            f"'{profile.name}' 연결 프로필을 삭제할까요?\n\n"
            "작업 이력과 저장된 연결은 삭제되지 않습니다.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply == QMessageBox.StandardButton.Yes:
            self.vm.delete_profile(profile.id)

    def _delete_with_unfinished_work(self, profile, unfinished: int) -> None:
        """미완료 작업이 있는 프로필 — 기본은 차단, 명시적 폐기를 고르면 폐기 후 삭제."""
        QMessageBox.warning(
            self,
            "연결 프로필 삭제",
            f"'{profile.name}' 프로필에 끝나지 않은 작업 {unfinished}건이 있어 바로 삭제할 수 없습니다.\n\n"
            "프로필을 지우면 그 작업은 어디에서도 이어서 진행할 수 없게 됩니다.\n"
            "먼저 마이그레이션 창에서 '이어서 진행'으로 작업을 끝내는 것을 권장합니다.",
        )
        reply = QMessageBox.question(
            self,
            "미완료 작업 폐기 후 삭제",
            f"미완료 작업 {unfinished}건을 폐기(취소 처리)하고 '{profile.name}' 프로필을 삭제할까요?\n\n"
            "폐기한 작업은 다시 이어서 진행할 수 없습니다.\n"
            "대상에 이미 옮긴 데이터와 작업 이력 기록은 지워지지 않습니다.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.vm.history_manager.abandon_incomplete_histories(profile.id)
        self.vm.delete_profile(profile.id)

    def start_migration(self):
        """마이그레이션 시작"""
        if not self.vm.current_profile:
            return

        profile = self.vm.current_profile

        if getattr(profile, "locked", False) is True:
            self.show_error(
                f"잠긴 프로필 '{profile.name}'로는 작업을 시작할 수 없습니다.\n"
                f"{profile.lock_reason}\n\n"
                "편집에서 연결 정보를 다시 입력하거나 프로필을 삭제하십시오."
            )
            return

        # 제한 모드에서는 새 작업만 막는다. 중단된 작업이 남아 있으면 반드시 열어 줘야 한다 —
        # 재개 경로를 막으면 소스와 대상이 어긋난 채로 복구할 방법이 사라진다.
        restricted = self.license_state is not None and self.license_state.is_restricted
        if restricted and not self._has_resumable_work(profile):
            self._explain_restricted_mode()
            return

        self.status_bar.showMessage(
            f"{self._migration_mode_text(profile)} 실행 준비 · {self._endpoint_summary(profile)}"
        )
        # restricted를 넘겨야 마법사 안에서도 '새 작업으로 진행'이 막힌다.
        # 여기 게이트만으로는 재개하러 들어간 사용자가 새 실행을 시작할 수 있다.
        dialog: MigrationWizardDialog | FileArchiveMigrationDialog
        if profile.source_kind == "postgres" and profile.target_kind == "postgres":
            dialog = MigrationWizardDialog(self, profile, restricted=restricted)
        else:
            dialog = FileArchiveMigrationDialog(self, profile, restricted=restricted)

        dialog.migration_running_changed.connect(self.set_migration_running)
        try:
            dialog.exec()
        finally:
            # 다이얼로그가 어떻게 끝나든 실행 표시는 내린다. 마지막 상태 변화를
            # 놓치면 트레이가 영원히 '실행 중'으로 남아 종료를 계속 되묻는다.
            self.set_migration_running(False)

        # 다이얼로그는 이 창의 자식이라 exec()가 끝나도 살아 있다.
        # 정리하지 않으면 마이그레이션을 열 때마다 쌓이고, 워커 결과가
        # 숨겨진 창으로 계속 배달된다.
        dialog.deleteLater()

        if self.history_dialog and not self.history_dialog.isHidden():
            self.history_dialog.refresh()

    def show_history_dialog(self):
        """작업 이력 다이얼로그 표시 (modeless 싱글톤)"""
        if self.history_dialog is None:
            self.history_dialog = HistoryDialog(self)

        if self.history_dialog.isHidden():
            self.history_dialog.show()
        else:
            self.history_dialog.refresh()
            self.history_dialog.raise_()
            self.history_dialog.activateWindow()

    def show_log_viewer(self):
        """로그 뷰어 표시"""
        if self.log_viewer_dialog is None:
            self.log_viewer_dialog = LogViewerDialog(self)

        if self.log_viewer_dialog.isHidden():
            self.log_viewer_dialog.show()
        else:
            self.log_viewer_dialog.raise_()
            self.log_viewer_dialog.activateWindow()

    # === 라이선스 ===

    def _has_resumable_work(self, profile) -> bool:
        """이 프로필에 이어서 끝내야 할 작업이 남아 있는가.

        조회가 실패하면 **있다고 본다.** 판정을 못 했다고 재개를 막으면,
        중단된 마이그레이션을 복구할 길이 사라진다. 여기서는 안전한 쪽이
        '열어 주는 쪽'이다.
        """
        try:
            return self.vm.history_manager.get_incomplete_history(profile.id) is not None
        except Exception:
            return True

    def _explain_restricted_mode(
        self, blocked: str = "새 마이그레이션을 시작할 수 없습니다."
    ) -> None:
        """왜 시작할 수 없는지 알리고 등록 창으로 안내한다."""
        state = self.license_state
        message = state.message if state else "라이선스를 확인할 수 없습니다."

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("라이선스")
        box.setText(blocked)
        box.setInformativeText(
            f"{message}\n\n중단된 작업의 재개와 검증·이력 조회는 계속 사용할 수 있습니다."
        )
        register_btn = box.addButton("라이선스 등록", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("닫기", QMessageBox.ButtonRole.RejectRole)
        box.exec()

        if box.clickedButton() is register_btn:
            self.show_license_dialog()

    def show_license_dialog(self) -> None:
        """라이선스 등록·상태 창을 연다."""
        from src.licensing import check_license
        from src.ui.dialogs.license_dialog import LicenseDialog

        state = self.license_state or check_license()
        dialog = LicenseDialog(self, state)
        dialog.exec()

        # 등록에 성공했으면 새 상태를 반영한다.
        self.set_license_state(dialog.state)
        dialog.deleteLater()

    def set_license_state(self, state) -> None:
        """라이선스 상태를 반영한다. 상태바 표시와 신규 시작 가능 여부가 여기서 갈린다."""
        self.license_state = state
        if state is None:
            return

        if state.is_restricted:
            self.status_bar.showMessage(f"제한 모드 · {state.message}")
        elif state.status.name == "EXPIRING":
            self.status_bar.showMessage(state.message)

        if hasattr(self, "migrate_action"):
            self.migrate_action.setToolTip(
                "제한 모드입니다. 중단된 작업의 재개만 가능합니다."
                if state.is_restricted
                else "선택한 연결로 마이그레이션을 시작합니다."
            )

    # === 트레이 아이콘 관련 메서드 ===

    def set_migration_running(self, is_running: bool):
        """마이그레이션 실행 여부를 트레이에 전달한다.

        트레이는 이 값으로 실행 중 아이콘을 바꾸고, 종료를 누를 때 되묻는다.
        트레이 설정에 실패한 환경에서는 `tray_icon`이 없으므로 조용히 넘어간다.
        """
        if self.tray_icon:
            self.tray_icon.set_migration_running(is_running)

    def closeEvent(self, event: QCloseEvent):
        """윈도우 닫기 이벤트 처리

        트레이 아이콘이 활성화되어 있으면 트레이로 최소화
        """
        if self.minimize_to_tray and self.tray_icon:
            # 트레이로 최소화
            event.ignore()
            self.hide()

            # 첫 최소화 시 안내 메시지
            if self.first_minimize:
                self.tray_icon.notify_first_minimize()
                self.first_minimize = False
        else:
            # 실제 종료 — 트레이가 없으면 창 닫기가 곧 앱 종료다. 워커를 멈추고 flush한 뒤
            # 조정자가 이벤트 루프를 끝낸다(감사 M-13). 예전엔 창만 닫히고 프로세스가 남았다.
            coordinator = getattr(self, "shutdown_coordinator", None)
            if coordinator is not None and not coordinator.is_finished:
                event.ignore()
                coordinator.request_shutdown()
                return
            event.accept()

    def changeEvent(self, event: QEvent):
        """윈도우 상태 변경 이벤트

        최소화 버튼 클릭 시 트레이로 숨김
        """
        if event.type() == QEvent.Type.WindowStateChange:
            if self.isMinimized() and self.minimize_to_tray and self.tray_icon:
                QTimer.singleShot(0, self, self._hide_if_still_minimized)
                event.ignore()
                return

        super().changeEvent(event)

    def _hide_if_still_minimized(self):
        if self.isMinimized() and self.isVisible() and self.minimize_to_tray and self.tray_icon:
            self.hide()
