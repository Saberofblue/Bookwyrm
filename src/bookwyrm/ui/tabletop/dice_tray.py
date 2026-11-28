"""The dice tray: a round button in the corner of the window, the panel it opens, and the
card that shows a roll.

Rolls come from three places: the panel's dice buttons, an expression typed into it, and
dice clicked in the text of a tome (see ReaderPane.rollRequested). They all end in
DiceTray.roll(), which keeps the log and shows the card.
"""

from __future__ import annotations

import random
import time

from PySide6.QtCore import QEvent, QObject, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from bookwyrm.tabletop import dice
from bookwyrm.ui.keys import hint
from bookwyrm.ui.theme import icons, palette

QUICK = (4, 6, 8, 10, 12, 20, 100)
LOG_LIMIT = 200
CARD_SECONDS = 7  # how long a roll's card stays up by itself
ROLE = Qt.ItemDataRole.UserRole
Shift, Alt = Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.AltModifier


def mode_for(expression: str, modifiers) -> str:
    """What holding a key while rolling means: Shift is advantage on a d20 roll and a
    critical hit on anything else; Alt is disadvantage."""
    try:
        d20 = dice.parse(expression).d20() is not None
    except dice.DiceError:
        return ""
    if modifiers & Shift:
        return dice.ADVANTAGE if d20 else dice.CRITICAL
    if modifiers & Alt and d20:
        return dice.DISADVANTAGE
    return ""


def heading(roll: dice.Roll) -> tuple[str, str]:
    """A roll's title in two parts, the second for emphasis: ("BITE", "TO HIT")."""
    what = roll.label or "Roll"
    first, _, second = what.partition(":")
    second = second.strip()
    if roll.mode:
        second = f"{second}, {roll.mode}" if second else roll.mode
    return first.strip().upper(), second.upper()


class RollCard(QWidget):
    """Draws one roll: what it was for, the dice that came up, and the total, large."""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.roll: dice.Roll | None = None
        self.setMinimumSize(300, 104)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def show_roll(self, roll: dice.Roll | None) -> None:
        self.roll = roll
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(340, 108)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = self.rect().adjusted(16, 10, -16, -10)
        small = QFont(self.font())
        small.setPixelSize(12)
        small.setBold(True)
        small.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.2)
        roll = self.roll
        if roll is None:
            painter.setFont(self.font())
            painter.setPen(QColor(palette.SILVER_500))
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                             "Roll some dice, or click dice in a tome's text.")
            return
        # the total, large, on the right
        big = QFont(self.font())
        big.setPixelSize(46)
        big.setBold(True)
        total = str(roll.total)
        total_width = max(64, QFontMetrics(big).horizontalAdvance(total) + 8)
        natural = roll.natural
        color = (palette.AMBER_300 if natural == 20 else palette.DANGER if natural == 1
                 else palette.SILVER_100)
        painter.setFont(big)
        painter.setPen(QColor(color))
        right = QRect(area.right() - total_width, area.top(), total_width, area.height())
        painter.drawText(right, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, total)
        painter.setPen(QColor(palette.STONE_500))
        divider = right.left() - 14
        painter.drawLine(divider, area.top() + 4, divider, area.bottom() - 4)
        left = QRect(area.left(), area.top(), divider - 12 - area.left(), area.height())

        # what it was for
        first, second = heading(roll)
        painter.setFont(small)
        metrics = QFontMetrics(small)
        painter.setPen(QColor(palette.SILVER_100))
        painter.drawText(left.left(), left.top() + metrics.ascent(),
                         first + (":" if second else ""))
        if second:
            painter.setPen(QColor(palette.FROST_300))
            painter.drawText(left.left() + metrics.horizontalAdvance(first + ": "),
                             left.top() + metrics.ascent(), second)
        line = left.top() + metrics.height() + 2
        if roll.source:
            painter.setPen(QColor(palette.SILVER_500))
            plain = QFont(self.font())
            plain.setPixelSize(12)
            painter.setFont(plain)
            painter.drawText(
                left.left(), line + QFontMetrics(plain).ascent(),
                QFontMetrics(plain).elidedText(roll.source, Qt.TextElideMode.ElideMiddle,
                                               left.width()))
        # the die and what came up
        middle = QFont(self.font())
        middle.setPixelSize(22)
        painter.setFont(middle)
        metrics = QFontMetrics(middle)
        base = left.top() + 58
        painter.drawPixmap(left.left(), base - 22, icons.pixmap("d20", 26, palette.SILVER_500))
        painter.setPen(QColor(palette.SILVER_100))
        painter.drawText(left.left() + 34, base,
                         metrics.elidedText(roll.breakdown, Qt.TextElideMode.ElideRight,
                                            left.width() - 34))
        # what was asked for
        painter.setFont(small)
        painter.setPen(QColor(palette.SILVER_500))
        painter.drawText(left.left(), left.bottom() - 2,
                         QFontMetrics(small).elidedText(roll.expression,
                                                        Qt.TextElideMode.ElideRight,
                                                        left.width()))
        if natural in (1, 20):
            painter.setPen(QColor(color))
            painter.drawText(right.adjusted(0, 0, 0, -2),
                             Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight,
                             "NATURAL 20" if natural == 20 else "NATURAL 1")


class DicePanel(QFrame):
    """The tray itself: the last roll, dice to click, a box to type in, and the log."""

    rollRequested = Signal(str, object)  # an expression, the keys held

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("dicePanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.card = RollCard(self)
        quick = QHBoxLayout()
        quick.setSpacing(4)
        self.quick: dict[int, QToolButton] = {}
        for sides in QUICK:
            button = QToolButton(self)
            button.setText(f"d{sides}")
            button.setToolTip(f"Roll 1d{sides}" + ("\nShift-click for advantage, Alt-click "
                                                   "for disadvantage" if sides == 20 else ""))
            button.setProperty("sides", sides)
            button.installEventFilter(self)  # to see which keys are held as it is clicked
            quick.addWidget(button)
            self.quick[sides] = button
        self.field = QLineEdit(self)
        self.field.setPlaceholderText("2d6+3, 4d6kh3, d20+5…")
        self.field.setToolTip("Type dice to roll and press Return. kh3 keeps the highest "
                              "three dice, kl1 the lowest one.")
        self.field.returnPressed.connect(self._typed)
        self.field.installEventFilter(self)
        self.problem = QLabel("", self)
        self.problem.setObjectName("catalogueNote")
        self.problem.setWordWrap(True)
        self.problem.hide()
        self.log = QListWidget(self)
        self.log.setObjectName("diceLog")
        self.log.setToolTip("Double-click a roll to make it again")
        self.log.itemDoubleClicked.connect(
            lambda item: self.rollRequested.emit(item.data(ROLE).expression,
                                                 Qt.KeyboardModifier.NoModifier))
        self.clear = QPushButton("Clear", self)
        self.clear.setAutoDefault(False)
        self.clear.clicked.connect(self.clear_log)
        keys = QLabel("Shift: advantage, or a critical hit · Alt: disadvantage", self)
        keys.setObjectName("subheading")
        keys.setWordWrap(True)
        foot = QHBoxLayout()
        foot.addWidget(keys, 1)
        foot.addWidget(self.clear)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 10)
        layout.setSpacing(8)
        layout.addWidget(self.card)
        layout.addLayout(quick)
        layout.addWidget(self.field)
        layout.addWidget(self.problem)
        layout.addWidget(self.log, 1)
        layout.addLayout(foot)
        self.setFixedSize(360, 470)
        self._held = Qt.KeyboardModifier.NoModifier

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.MouseButtonRelease and watched in self.quick.values():
            if event.button() == Qt.MouseButton.LeftButton and watched.rect().contains(
                    event.position().toPoint()):
                self.rollRequested.emit(f"1d{watched.property('sides')}", event.modifiers())
        elif event.type() == QEvent.Type.KeyPress and watched is self.field:
            self._held = event.modifiers()
        return super().eventFilter(watched, event)

    def _typed(self) -> None:
        text = self.field.text().strip()
        if text:
            self.rollRequested.emit(text, self._held)

    def complain(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def add(self, roll: dice.Roll) -> None:
        self.card.show_roll(roll)
        self.complain("")
        told = f"{roll.total}    {roll.expression}  →  {roll.breakdown}"
        if roll.label or roll.mode:
            told += "\n" + " · ".join(part for part in (roll.label, roll.mode) if part)
        if roll.source:
            told += ("\n" if "\n" not in told else " · ") + roll.source
        item = QListWidgetItem(told)
        item.setData(ROLE, roll)
        item.setToolTip(time.strftime("Rolled at %H:%M:%S"))
        self.log.insertItem(0, item)
        while self.log.count() > LOG_LIMIT:
            self.log.takeItem(self.log.count() - 1)

    def clear_log(self) -> None:
        self.log.clear()
        self.card.show_roll(None)


class DiceTray(QObject):
    """Owns the corner button, the panel and the card, and makes every roll."""

    rolled = Signal(object)  # the dice.Roll just made

    def __init__(self, window: QWidget):
        super().__init__(window)
        self.window = window
        self.rng = random.SystemRandom()
        self.button = QToolButton(window)
        self.button.setObjectName("diceButton")
        self.button.setIcon(icons.icon("d20", palette.SILVER_100))
        self.button.setIconSize(QSize(28, 28))
        self.button.setFixedSize(48, 48)
        self.button.setCheckable(True)
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.setToolTip(f"Dice tray ({hint('Ctrl+R')})")
        self.button.toggled.connect(self._toggled)
        self.panel = DicePanel(window)
        self.panel.hide()
        self.panel.rollRequested.connect(self._asked)
        self.toast = QFrame(window)
        self.toast.setObjectName("diceToast")
        self.toast.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.card = RollCard(self.toast)
        inside = QVBoxLayout(self.toast)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.addWidget(self.card)
        self.toast.setFixedSize(360, 112)
        self.toast.hide()
        self.card.clicked.connect(lambda: self.button.setChecked(True))
        self._fade = QTimer(self, singleShot=True, interval=CARD_SECONDS * 1000)
        self._fade.timeout.connect(self.toast.hide)
        self._on = True
        window.installEventFilter(self)
        self.button.show()  # needed when the window is already on screen
        self.reposition()

    # -- showing and hiding ---------------------------------------------------------------

    def set_enabled(self, on: bool) -> None:
        """Switch the tray on or off with the tabletop pack."""
        self._on = on
        self.button.setVisible(on)
        if not on:
            self.button.setChecked(False)
            self.toast.hide()
        self.reposition()

    def is_enabled(self) -> bool:
        return self._on

    def toggle(self) -> None:
        if self._on:
            self.button.setChecked(not self.button.isChecked())

    def _toggled(self, open_: bool) -> None:
        self.panel.setVisible(open_)
        if open_:
            self.toast.hide()
            self.reposition()
            self.panel.raise_()
            self.panel.field.setFocus()
        self.button.raise_()

    def eventFilter(self, watched, event) -> bool:
        if watched is self.window and event.type() == QEvent.Type.Resize:
            self.reposition()
        return super().eventFilter(watched, event)

    def reposition(self) -> None:
        """Keep everything in the window's bottom right corner, clear of the status bar
        and of a scroll bar at the edge."""
        window = self.window
        floor = window.height() - 16
        bar = window.statusBar() if hasattr(window, "statusBar") else None
        if bar is not None and bar.isVisible():
            floor -= bar.height()
        right = window.width() - 30
        self.button.move(right - self.button.width(), floor - self.button.height())
        above = floor - self.button.height() - 10
        self.panel.move(right - self.panel.width(), max(4, above - self.panel.height()))
        self.toast.move(right - self.button.width() - 12 - self.toast.width(),
                        floor - self.toast.height())
        for widget in (self.toast, self.panel, self.button):
            widget.raise_()

    # -- rolling -------------------------------------------------------------------------------

    def _asked(self, expression: str, modifiers) -> None:
        self.roll(expression, mode=mode_for(expression, modifiers))

    def roll(self, expression: str, label: str = "", source: str = "",
             mode: str = "") -> dice.Roll | None:
        """Roll, log it and show it. Returns None (and says why in the panel) if the
        text is not dice."""
        if not self._on:
            return None
        try:
            made = dice.roll(expression, self.rng, label, mode, source)
        except dice.DiceError as problem:
            self.panel.complain(str(problem))
            return None
        self.panel.add(made)
        if not self.panel.isVisible():
            self.card.show_roll(made)
            self.reposition()
            self.toast.show()
            self.toast.raise_()
            self._fade.start()
        self.rolled.emit(made)
        return made

    def roll_rollable(self, rollable: dice.Rollable, modifiers, source: str = "") -> None:
        """Dice clicked in a tome's text."""
        label = rollable.label or ("Attack: to hit" if rollable.kind == "attack" else "")
        self.roll(rollable.expression, label, source, mode_for(rollable.expression, modifiers))

