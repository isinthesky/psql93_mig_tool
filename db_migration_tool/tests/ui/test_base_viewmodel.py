"""
BaseViewModel 테스트
"""

import pytest

from src.ui.viewmodels.base_viewmodel import BaseViewModel


class TestBaseViewModel:
    """BaseViewModel 기본 동작 테스트"""

    @pytest.fixture
    def viewmodel(self):
        """BaseViewModel 픽스처"""
        return BaseViewModel()

    def test_initial_state(self, viewmodel):
        """초기 상태 확인"""
        assert viewmodel.is_loading is False
        assert viewmodel.error_message is None

    def test_loading_changed_emits_only_on_transitions(self, viewmodel):
        changes = []
        viewmodel.loading_changed.connect(changes.append)

        for loading in (False, True, True, False, True):
            viewmodel.is_loading = loading
            assert viewmodel.is_loading is loading

        assert changes == [True, False, True]

    def test_handle_error_emits_signal(self, viewmodel, qtbot):
        """오류 처리 시 시그널 발행 확인"""
        # Given: 테스트 오류 생성
        test_error = RuntimeError("Test error message")

        # When: 오류 처리
        with qtbot.waitSignal(viewmodel.error_occurred, timeout=1000) as blocker:
            viewmodel.handle_error(test_error)

        # Then: 시그널 발행 및 메시지 저장 확인
        assert blocker.args == ["Test error message"]
        assert viewmodel.error_message == "Test error message"

    def test_send_message_emits_signal(self, viewmodel, qtbot):
        """메시지 발송 시 시그널 발행 확인"""
        # When: 메시지 발송
        with qtbot.waitSignal(viewmodel.message_sent, timeout=1000) as blocker:
            viewmodel.send_message("Test Title", "Test Message")

        # Then: 시그널 발행 확인
        assert blocker.args == ["Test Title", "Test Message"]
