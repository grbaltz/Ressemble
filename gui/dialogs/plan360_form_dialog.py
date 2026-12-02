from pathlib import Path
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton,
    QStackedWidget, QVBoxLayout, QWidget,
)
from PySide6.QtCore import Qt, QThread, QUrl
from PySide6.QtGui import QDesktopServices
from gui.icons import icon, icon_label
from gui.theme import OK, ON_ACCENT, TEXT
from gui.widgets.elided_label import ElidedLabel
from gui.widgets.file_source_row import FileSourceRow
from gui.workers.plan360_form_worker import Plan360FormWorker

PAGE_FORM = 0
PAGE_WORKING = 1
PAGE_DONE = 2

DIALOG_WIDTH = 560
MARGIN = 24


def default_output_path(source):
    """Next to the report, named "<report> - fillable.pdf" -- or with a
    number added if that name's taken, so nothing is overwritten unasked."""
    source = Path(source)
    candidate = source.with_name(f"{source.stem} - fillable.pdf")
    number = 2
    while candidate.exists():
        candidate = source.with_name(f"{source.stem} - fillable ({number}).pdf")
        number += 1
    return candidate


class Plan360FormDialog(QDialog):
    """Adds "Updated value" and "Comments" boxes to a Plan 360 report so the
    changes can be filled in on screen. A tool of its own: it has no part in
    building a client report, and shares nothing with it."""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Plan 360 update form")
        # Fixed, so how far the wrapped text runs is known (see _reserve_height).
        self.setFixedWidth(DIALOG_WIDTH)

        self._source = None
        self._output = None
        self._thread = None
        self._worker = None
        self._working = False

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_form_page())
        self.pages.addWidget(self._build_working_page())
        self.pages.addWidget(self._build_done_page())

        layout = QVBoxLayout()
        layout.setContentsMargins(MARGIN, 22, MARGIN, 20)
        layout.addWidget(self.pages)
        self.setLayout(layout)

        self._sync_form()

    # --- pages ---

    def _build_form_page(self):
        tile = icon_label("form", "#9A5A00", 22)
        tile.setFixedSize(40, 40)
        tile.setProperty("class", "icon-tile")

        title = QLabel("Plan 360 update form")
        title.setProperty("class", "title")
        subtitle = QLabel(
            "Adds Updated value and Comments boxes to every line item of a Plan 360 "
            "report, so changes can be filled in on screen."
        )
        subtitle.setProperty("class", "subtitle")
        subtitle.setWordWrap(True)
        # Beside the icon tile: the dialog less margins, the tile and its gap.
        self._reserve_height(subtitle, DIALOG_WIDTH - 2 * MARGIN - 40 - 12)

        heading_text = QVBoxLayout()
        heading_text.setSpacing(2)
        heading_text.addWidget(title)
        heading_text.addWidget(subtitle)
        heading = QHBoxLayout()
        heading.setSpacing(12)
        heading.addWidget(tile, 0, Qt.AlignmentFlag.AlignTop)
        heading.addLayout(heading_text, 1)

        self.source_row = FileSourceRow("Plan 360 report", {".pdf"}, "Drop the Plan 360 PDF here")
        self.source_row.browse_clicked.connect(self._browse_source)
        self.source_row.file_dropped.connect(self._set_source)
        self.source_row.cleared.connect(lambda: self._set_source(None))

        self.save_label = QLabel("Save as")
        self.save_label.setProperty("class", "field-label")
        self.save_path = ElidedLabel("")
        self.change_button = QPushButton("Change")
        self.change_button.setProperty("class", "link")
        self.change_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.change_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.change_button.clicked.connect(self._choose_output)

        save_row = QHBoxLayout()
        save_row.setSpacing(8)
        save_row.addWidget(self.save_path, 1)
        save_row.addWidget(self.change_button)
        self.save_box = QWidget()
        save_layout = QVBoxLayout()
        save_layout.setContentsMargins(0, 0, 0, 0)
        save_layout.setSpacing(4)
        save_layout.addWidget(self.save_label)
        save_layout.addLayout(save_row)
        self.save_box.setLayout(save_layout)

        self.error_banner = QFrame()
        self.error_banner.setProperty("class", "banner")
        self.error_text = QLabel("")
        self.error_text.setWordWrap(True)
        banner_layout = QHBoxLayout()
        banner_layout.setContentsMargins(10, 8, 10, 8)
        banner_layout.addWidget(self.error_text, 1)
        self.error_banner.setLayout(banner_layout)
        self.error_banner.setVisible(False)

        close_button = QPushButton("Close")
        close_button.clicked.connect(self.reject)
        self.create_button = QPushButton("Create form")
        self.create_button.setProperty("class", "primary")
        self.create_button.setIcon(icon("play", ON_ACCENT, 16))
        self.create_button.setDefault(True)
        self.create_button.clicked.connect(self._create)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        buttons.addWidget(close_button)
        buttons.addWidget(self.create_button)

        page = QWidget()
        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        layout.addLayout(heading)
        layout.addWidget(self.source_row)
        layout.addWidget(self.save_box)
        layout.addWidget(self.error_banner)
        layout.addSpacing(4)
        layout.addLayout(buttons)
        page.setLayout(layout)
        return page

    def _build_working_page(self):
        title = QLabel("Creating the form…")
        title.setProperty("class", "title")
        title.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        hint = QLabel("Longer reports take a few seconds.")
        hint.setProperty("class", "subtitle")
        hint.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        bar = QProgressBar()
        bar.setRange(0, 0)
        bar.setFixedHeight(10)

        page = QWidget()
        layout = QVBoxLayout()
        layout.setContentsMargins(40, 36, 40, 36)
        layout.setSpacing(10)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addSpacing(8)
        layout.addWidget(bar)
        page.setLayout(layout)
        return page

    def _build_done_page(self):
        mark = icon_label("check", OK, 34)
        mark.setFixedSize(64, 64)
        mark.setProperty("class", "done-mark")

        title = QLabel("Form ready")
        title.setProperty("class", "title")
        title.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self.done_path = ElidedLabel("")
        self.done_path.setProperty("class", "subtitle")
        self.done_path.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.done_summary = QLabel("")
        self.done_summary.setProperty("class", "status")
        self.done_summary.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self.open_button = QPushButton("Open form")
        self.open_button.setProperty("class", "primary")
        self.open_button.setIcon(icon("external-link", ON_ACCENT, 16))
        self.open_button.clicked.connect(self._open_output)
        folder_button = QPushButton("Show in folder")
        folder_button.setIcon(icon("folder", TEXT, 16))
        folder_button.clicked.connect(self._show_folder)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)
        buttons.addWidget(self.open_button)
        buttons.addWidget(folder_button)
        buttons.addStretch(1)

        another = QPushButton("Make another")
        another.setProperty("class", "link")
        another.setCursor(Qt.CursorShape.PointingHandCursor)
        another.clicked.connect(self._start_over)
        close_button = QPushButton("Close")
        close_button.clicked.connect(self.accept)
        footer = QHBoxLayout()
        footer.addWidget(another)
        footer.addStretch(1)
        footer.addWidget(close_button)

        page = QWidget()
        layout = QVBoxLayout()
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(mark, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(4)
        layout.addWidget(title)
        layout.addWidget(self.done_path)
        layout.addWidget(self.done_summary)
        layout.addSpacing(10)
        layout.addLayout(buttons)
        layout.addSpacing(14)
        layout.addLayout(footer)
        page.setLayout(layout)
        return page

    # --- choosing files ---

    def _browse_source(self):
        filename, _ = QFileDialog.getOpenFileName(
            self, "Choose the Plan 360 report", self.settings.value("lastPlan360Dir"), "PDF Files (*.pdf)"
        )
        if filename:
            self._set_source(filename)

    def _set_source(self, path):
        self._source = path or None
        if path:
            self.settings.setValue("lastPlan360Dir", str(Path(path).parent))
            self._output = str(default_output_path(path))
        else:
            self._output = None
        self.source_row.set_path(self._source)
        self._show_error("")
        self._sync_form()

    def _choose_output(self):
        filename, _ = QFileDialog.getSaveFileName(
            self, "Save the form as", self._output or "", "PDF Files (*.pdf)"
        )
        if filename:
            if not filename.lower().endswith(".pdf"):
                filename += ".pdf"
            self._output = filename
            self._show_error("")
            self._sync_form()

    def _sync_form(self):
        has_source = self._source is not None
        self.save_box.setVisible(has_source)
        if has_source and self._output:
            self.save_path.setText(self._output)
            self.save_path.setToolTip(self._output)
        self.create_button.setEnabled(has_source)

    def _show_error(self, message):
        self.error_text.setText(message)
        # Inside the banner's 10px side margins.
        self._reserve_height(self.error_text, DIALOG_WIDTH - 2 * MARGIN - 20)
        self.error_banner.setVisible(bool(message))

    @staticmethod
    def _reserve_height(label, width):
        """A wrapped label inside a QStackedWidget can't tell the layout how
        tall it needs to be at a given width, so it gets squeezed to one
        line. Work out the wrapped height and ask for it outright."""
        rect = label.fontMetrics().boundingRect(0, 0, width, 10000, Qt.TextFlag.TextWordWrap, label.text())
        label.setMinimumHeight(rect.height())

    # --- running ---

    def _create(self):
        if not self._source or not self._output or self._working:
            return
        if Path(self._output).resolve() == Path(self._source).resolve():
            self._show_error("The form can't replace the original report. Choose a different name.")
            return

        self._show_error("")
        self._working = True
        self.pages.setCurrentIndex(PAGE_WORKING)

        # Owned by the dialog and never deleted before it: dropping the last
        # reference to a QThread from a slot that runs as the thread winds
        # down destroys it mid-shutdown, which crashes.
        self._thread = QThread(self)
        self._worker = Plan360FormWorker(self._source, self._output)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.succeeded.connect(self._on_succeeded)
        self._worker.failed.connect(self._on_failed)
        self._worker.succeeded.connect(self._thread.quit)
        self._worker.failed.connect(self._thread.quit)
        self._thread.finished.connect(self._worker.deleteLater)
        self._thread.start()

    def _on_succeeded(self, result):
        self._working = False
        self.done_path.setText(self._output)
        self.done_path.setToolTip(self._output)

        pages = result["pages_out"]
        items, amounts = result["items"], result["amounts"]
        self.done_summary.setText(
            f"{pages} page{'s' if pages != 1 else ''} · {items} line item{'s' if items != 1 else ''}"
            f" · {amounts} with an Updated value box"
        )
        self.pages.setCurrentIndex(PAGE_DONE)

    def _on_failed(self, message):
        self._working = False
        self._show_error(message)
        self.pages.setCurrentIndex(PAGE_FORM)

    def _start_over(self):
        self._set_source(None)
        self.pages.setCurrentIndex(PAGE_FORM)

    def _open_output(self):
        if self._output:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._output))

    def _show_folder(self):
        if self._output:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self._output).parent)))

    # --- closing ---

    def reject(self):
        # The conversion can't be stopped part way; let it finish rather
        # than close the window on a thread that's still writing.
        if not self._working:
            super().reject()

    def done(self, result):
        # Let the thread finish shutting down before the dialog (its parent)
        # can be destroyed.
        if self._thread is not None:
            self._thread.wait()
        super().done(result)
