from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QHBoxLayout, QMenu
from PySide6.QtCore import Qt, Signal, QPoint
from gui.icons import icon_label, icon
from gui.theme import repolish, ON_ACCENT

HEADER_TEXT = "#E6E8EB"


class AppHeader(QFrame):
    """The charcoal bar across the top: product name on the left; on the
    right a Tools menu (extras that have nothing to do with building a
    report) and a button that flips between the report builder and the
    Library, with a status dot showing whether the Library needs attention."""

    library_clicked = Signal()
    plan360_form_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("class", "header")
        self.setFixedHeight(52)

        logo = icon_label("files", ON_ACCENT, 18)
        logo.setProperty("class", "logo-mark")
        logo.setFixedSize(28, 28)

        title = QLabel("Ressemble")
        title.setProperty("class", "header-title")

        self.dot = QLabel()
        self.dot.setProperty("class", "dot")
        self.dot.setFixedSize(8, 8)

        self.library_button = QPushButton()
        self.library_button.setProperty("class", "header-button")
        self.library_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.library_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.library_button.clicked.connect(self.library_clicked)

        button_layout = QHBoxLayout()
        button_layout.setContentsMargins(0, 0, 12, 0)
        button_layout.addStretch(1)
        button_layout.addWidget(self.dot)
        self.library_button.setLayout(button_layout)

        self.tools_button = QPushButton("Tools")
        self.tools_button.setProperty("class", "header-button")
        self.tools_button.setIcon(icon("tools", HEADER_TEXT, 16))
        self.tools_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tools_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.tools_button.setStyleSheet("QPushButton { padding-right: 30px; }")
        self.tools_button.clicked.connect(self._show_tools_menu)

        chevron_layout = QHBoxLayout()
        chevron_layout.setContentsMargins(0, 0, 10, 0)
        chevron_layout.addStretch(1)
        chevron = icon_label("chevron-down", HEADER_TEXT, 14)
        chevron.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        chevron_layout.addWidget(chevron)
        self.tools_button.setLayout(chevron_layout)

        layout = QHBoxLayout()
        layout.setContentsMargins(20, 0, 20, 0)
        layout.setSpacing(10)
        layout.addWidget(logo)
        layout.addWidget(title)
        layout.addStretch(1)
        layout.addWidget(self.tools_button)
        layout.addWidget(self.library_button)
        self.setLayout(layout)

        self.show_library_button()
        self.set_status("ok", "Library is ready")

    def _show_tools_menu(self):
        menu = QMenu(self)
        action = menu.addAction(icon("form", "#20242A", 16), "Plan 360 update form\u2026")
        action.triggered.connect(self.plan360_form_requested)
        menu.exec(self.tools_button.mapToGlobal(QPoint(0, self.tools_button.height() + 4)))

    def set_navigation_visible(self, visible):
        """Hides the Tools and Library buttons, for first-time setup, when
        the Library is the only place to be."""
        self.tools_button.setVisible(visible)
        self.library_button.setVisible(visible)

    def show_library_button(self):
        self.library_button.setText("Library")
        self.library_button.setIcon(icon("books", HEADER_TEXT, 16))
        self.library_button.setStyleSheet("QPushButton { padding-right: 32px; }")

    def show_back_button(self):
        self.library_button.setText("Back to report")
        self.library_button.setIcon(icon("arrow-left", HEADER_TEXT, 16))
        self.library_button.setStyleSheet("QPushButton { padding-right: 12px; }")

    def set_dot_visible(self, visible):
        self.dot.setVisible(visible)

    def set_status(self, state, tooltip=""):
        """state: "ok", "warn" or "busy" (scanning)."""
        self.dot.setProperty("state", state)
        repolish(self.dot)
        self.library_button.setToolTip(tooltip)
