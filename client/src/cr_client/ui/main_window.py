from __future__ import annotations

from .. import __version__
from ..context import AppContext
from .fluent import FluentIcon, FluentWindow, NavigationItemPosition
from .history_view import HistoryView
from .law_view import LawView
from .playbook_view import PlaybookView
from .review_view import ReviewView
from .settings_view import SettingsView

WIDE = 1500  # cửa sổ từ mức này thì thanh bên hiện cả nhãn


class MainWindow(FluentWindow):
    def __init__(self, context: AppContext):
        super().__init__()
        self.ctx = context
        self.setWindowTitle(f"Contract Reviewer {__version__}")
        self.resize(1280, 820)
        self.review = ReviewView(context, self)
        self.history = HistoryView(context, self)
        self.playbook = PlaybookView(context, self)
        self.laws = LawView(self)
        self.settings = SettingsView(context, self)
        self.addSubInterface(self.review, FluentIcon.DOCUMENT, "Rà soát")
        self.addSubInterface(self.history, FluentIcon.HISTORY, "Lịch sử")
        self.addSubInterface(self.playbook, FluentIcon.BOOK_SHELF, "Playbook")
        self.addSubInterface(self.laws, FluentIcon.DICTIONARY, "Điều luật")
        self.addSubInterface(
            self.settings, FluentIcon.SETTING, "Cài đặt", NavigationItemPosition.BOTTOM
        )

        self.navigationInterface.setExpandWidth(170)
        self._wide = False

        self.history.open_requested.connect(self.open_session)
        self.review.settings_requested.connect(lambda: self.switchTo(self.settings))
        self.settings.saved.connect(self.review.refresh_backend_label)

    def open_session(self, session_id: int) -> None:
        if self.review.open_session(session_id):
            self.switchTo(self.review)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        wide = self.width() >= WIDE
        if hasattr(self, "_wide") and wide != self._wide:
            self._wide = wide
            panel = self.navigationInterface.panel
            if wide:
                panel.expand(useAni=False)
            else:
                panel.collapse()

    def closeEvent(self, event):
        self.review.wait_for_thread()
        super().closeEvent(event)
