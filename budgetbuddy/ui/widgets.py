"""Shared Qt pieces: theme, dialog base, cards, buttons and message boxes.

This is shell code: small stateful Qt objects. Anything that decides what to
show lives in :mod:`budgetbuddy.ui.logic` and :mod:`budgetbuddy.ui.palette`.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, Signal
from PySide6.QtGui import QFocusEvent, QFont, QKeyEvent, QKeySequence
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from budgetbuddy import APP_NAME
from budgetbuddy.prefs import DEFAULT_TEXT_SIZE, MAX_TEXT_SIZE, MIN_TEXT_SIZE
from budgetbuddy.ui.palette import Palette, other_theme, palette_for, stylesheet

ICONS = Path(__file__).resolve().parent / "icons"


class Theme(QObject):
    """The current theme and text size; applies the style sheet app-wide (§5.1a).

    ``changed`` fires after every change, so charts and painted cells repaint.
    """

    changed = Signal()

    def __init__(self, app: QApplication, theme: str, size: int) -> None:
        super().__init__(app)
        self.app = app
        self.theme = "dark" if theme == "dark" else "light"
        self.size = max(MIN_TEXT_SIZE, min(MAX_TEXT_SIZE, size))
        self.apply()

    @property
    def palette(self) -> Palette:
        """The colors in use."""
        return palette_for(self.theme)

    def apply(self) -> None:
        """Install the style sheet and base font for the current theme and size."""
        font = QFont(self.app.font())
        font.setPointSize(self.size)
        self.app.setFont(font)
        self.app.setStyleSheet(stylesheet(self.palette, self.size, str(ICONS)))
        self.changed.emit()

    def set_theme(self, theme: str) -> None:
        """Switch to ``theme`` ("light" / "dark") at once, everywhere."""
        new = "dark" if theme == "dark" else "light"
        if new != self.theme:
            self.theme = new
            self.apply()

    def toggle(self) -> None:
        """Switch between Light and Dark (Ctrl+T)."""
        self.set_theme(other_theme(self.theme))

    def bump(self, delta: int) -> None:
        """Change the text size by ``delta`` points, within 8–32."""
        new = max(MIN_TEXT_SIZE, min(MAX_TEXT_SIZE, self.size + delta))
        if new != self.size:
            self.size = new
            self.apply()

    def reset_size(self) -> None:
        """Go back to the default text size (11 pt)."""
        if self.size != DEFAULT_TEXT_SIZE:
            self.size = DEFAULT_TEXT_SIZE
            self.apply()


def is_typing(widget: QWidget | None) -> bool:
    """Return whether ``widget`` is a text entry, where shortcuts must not fire (§5.1b)."""
    if widget is None:
        return False
    if isinstance(widget, (QLineEdit, QAbstractSpinBox, QPlainTextEdit, QTextEdit)):
        return True
    if isinstance(widget, QComboBox):
        return widget.isEditable()
    parent = widget.parentWidget()
    # A combobox's dropdown list belongs to the combobox.
    return isinstance(parent, QComboBox) and parent.isEditable()


class FocusTips(QObject):
    """Show a widget's tooltip when it gets keyboard focus (§5.1a), not only on hover."""

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.FocusIn and isinstance(obj, QWidget) and isinstance(event, QFocusEvent):
            reason = event.reason()
            if reason in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason) and obj.toolTip():
                QToolTip.showText(obj.mapToGlobal(QPoint(0, obj.height())), obj.toolTip(), obj)
        return False


def label(text: str = "", role: str = "", *, wrap: bool = False, tone: str = "") -> QLabel:
    """Return a label; ``role`` picks a style (heading, title, caption, error, stat, kbd)."""
    lbl = QLabel(text)
    if role:
        lbl.setProperty("role", role)
    if tone:
        lbl.setProperty("tone", tone)
    lbl.setWordWrap(wrap)
    return lbl


def muted(text: str = "", *, wrap: bool = True) -> QLabel:
    """Return a secondary-text label."""
    lbl = QLabel(text)
    lbl.setProperty("muted", True)
    lbl.setWordWrap(wrap)
    return lbl


def restyle(widget: QWidget) -> None:
    """Re-read style-sheet properties after a dynamic property changed."""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


def set_tone(lbl: QLabel, tone: str) -> None:
    """Color a label good / warn / plain ("")."""
    if lbl.property("tone") != tone:
        lbl.setProperty("tone", tone)
        restyle(lbl)


def button(text: str, tip: str = "", on_click: Callable[[], object] | None = None, *,
           primary: bool = False, danger: bool = False, tone: str = "") -> QPushButton:
    """Return a push button with a tooltip, colored by what it does (§5.1a Buttons).

    Args:
        text: the button's label.
        tip: its tooltip (name the shortcut, if any).
        on_click: called with no arguments when it is clicked.
        primary: the filled accent button (add, save, go on).
        danger: the red button (delete, remove, reset).
        tone: "edit" (blue: change the selected item) or "tool" (teal: check or bring in
            data); "" is the plain button (cancel, show, hide, select).
    """
    btn = QPushButton(text)
    btn.setAutoDefault(False)
    if tip:
        btn.setToolTip(tip)
    if primary:
        btn.setProperty("primary", True)
    if danger:
        btn.setProperty("danger", True)
    if tone:
        btn.setProperty("tone", tone)
    if on_click is not None:
        btn.clicked.connect(lambda _checked=False: on_click())
    return btn


def separator() -> QFrame:
    """Return a thin horizontal line."""
    line = QFrame()
    line.setProperty("role", "separator")
    line.setFrameShape(QFrame.Shape.NoFrame)
    return line


class Card(QFrame):
    """A rounded panel with an optional heading and a vertical body layout."""

    def __init__(self, title: str = "", subtitle: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(18, 16, 18, 16)
        self.body.setSpacing(10)
        if title:
            self.body.addWidget(label(title, "heading"))
        if subtitle:
            self.body.addWidget(muted(subtitle))


class StatCard(QFrame):
    """A small card with a caption over one big figure (the Month and Projections totals)."""

    def __init__(self, caption: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StatCard")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 12, 16, 12)
        box.setSpacing(2)
        self.caption = label(caption, "caption")
        self.value = label("", "stat")
        self.value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.caption)
        box.addWidget(self.value)
        self.note = muted("", wrap=False)
        self.note.hide()
        box.addWidget(self.note)
        self.extra = QVBoxLayout()
        self.extra.setSpacing(4)
        box.addLayout(self.extra)
        box.addStretch(1)

    def show_value(self, value: str, tone: str = "", tip: str = "", note: str = "") -> None:
        """Show ``value`` colored by ``tone`` ("", "good" or "warn"), with an optional ``note`` under it."""
        self.value.setText(value)
        set_tone(self.value, tone)
        self.setToolTip(tip)
        self.note.setText(note)
        self.note.setVisible(bool(note))


class Prompts:
    """Message boxes and file pickers, in one place so tests can answer them.

    Each method blocks until the user answers, like the dialogs it opens.
    """

    def __init__(self, parent: QWidget) -> None:
        self.parent = parent

    def info(self, text: str, title: str = APP_NAME) -> None:
        """Tell the user something."""
        QMessageBox.information(self.parent, title, text)

    def warn(self, text: str, title: str = APP_NAME) -> None:
        """Warn the user (e.g. the same-name overlap)."""
        QMessageBox.warning(self.parent, title, text)

    def error(self, text: str, title: str = APP_NAME) -> None:
        """Show an error."""
        QMessageBox.critical(self.parent, title, text)

    def ask(self, text: str, title: str = APP_NAME, *, ok: str = "OK", danger: bool = False) -> bool:
        """Ask to go ahead; True when the user picks ``ok``. Cancel is the default."""
        box = QMessageBox(QMessageBox.Icon.Warning if danger else QMessageBox.Icon.Question, title, text,
                          parent=self.parent)
        yes = box.addButton(ok, QMessageBox.ButtonRole.AcceptRole)
        no = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(no)
        box.setEscapeButton(no)
        box.exec()
        return box.clickedButton() is yes

    def open_file(self, title: str, filters: str) -> Path | None:
        """Ask for a file to read; None when cancelled."""
        path, _ = QFileDialog.getOpenFileName(self.parent, title, "", filters)
        return Path(path) if path else None

    def save_file(self, title: str, filters: str, suggested: str = "") -> Path | None:
        """Ask where to write a file; None when cancelled."""
        path, _ = QFileDialog.getSaveFileName(self.parent, title, suggested, filters)
        return Path(path) if path else None


class Dialog(QDialog):
    """A modal dialog with BudgetBuddy's keys and layout (§5.1a, §5.1b).

    Escape cancels; Ctrl+Enter runs the main button; Enter activates a focused
    button and, in a line edit, combobox or spin box, moves to the next field
    (in a multi-line note it inserts a new line). The body scrolls when it is
    taller than the screen while the button row stays visible.
    """

    def __init__(self, parent: QWidget | None, title: str, *, scroll: bool = True) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self._primary: Callable[[], object] | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.content = QWidget()
        self.content.setObjectName("Page")
        self.body = QVBoxLayout(self.content)
        self.body.setContentsMargins(22, 20, 22, 16)
        self.body.setSpacing(10)
        if scroll:
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.Shape.NoFrame)
            area.setWidget(self.content)
            outer.addWidget(area, 1)
        else:
            outer.addWidget(self.content, 1)
        outer.addWidget(separator())
        bar = QWidget()
        self.buttons = QHBoxLayout(bar)
        self.buttons.setContentsMargins(22, 12, 22, 14)
        self.buttons.setSpacing(8)
        outer.addWidget(bar)

    def set_buttons(self, primary: str, on_primary: Callable[[], object], *, cancel: str = "Cancel",
                    primary_tip: str = "", extra: Sequence[QPushButton] = ()) -> QPushButton:
        """Fill the button row: ``extra`` on the left, Cancel and the main button on the right."""
        for b in extra:
            self.buttons.addWidget(b)
        self.buttons.addStretch(1)
        self.cancel_button = button(cancel, "Cancel (Escape).", self.reject)
        self.primary_button = button(primary, primary_tip or f"{primary} (Ctrl+Enter).", on_primary, primary=True)
        self.buttons.addWidget(self.cancel_button)
        self.buttons.addWidget(self.primary_button)
        self._primary = on_primary
        return self.primary_button

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if ctrl:
                if self._primary is not None:
                    self._primary()
                return
            focus = self.focusWidget()
            if isinstance(focus, QAbstractButton):
                focus.click()
                return
            if isinstance(focus, (QLineEdit, QComboBox, QAbstractSpinBox)):
                self.focusNextChild()
                return
            return
        if key == Qt.Key.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        # Notes and combobox editors take Enter themselves; Ctrl+Enter still saves.
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            if ctrl and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._primary is not None:
                self._primary()
                return True
            if (not ctrl and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                    and isinstance(obj, QComboBox) and obj.isEditable()):
                self.focusNextChild()
                return True
        return False

    def watch_keys(self, *widgets: QWidget) -> None:
        """Route Ctrl+Enter (and Enter in an editable combobox) through this dialog."""
        for w in widgets:
            w.installEventFilter(self)

    def fit(self, min_width: int = 420, max_height_share: float = 0.85) -> None:
        """Size the dialog to its content, capped to the screen (§5.1a)."""
        self.adjustSize()
        screen = self.screen().availableGeometry() if self.screen() is not None else None
        width = max(min_width, self.sizeHint().width())
        height = self.content.sizeHint().height() + 90
        if screen is not None:
            width = min(width, screen.width() - 40)
            height = min(height, int(screen.height() * max_height_share))
        self.resize(width, height)


def shortcut_text(seq: str) -> str:
    """Return a key sequence as the platform writes it (for tooltips)."""
    return QKeySequence(seq).toString(QKeySequence.SequenceFormat.NativeText)
