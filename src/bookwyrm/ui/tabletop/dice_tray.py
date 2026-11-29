"""The dice tray: a round button in the corner of the window, the panel it opens, and the
card that shows a roll.

Rolls come from two places: the panel's box of dice (gathered with its dice buttons or
typed, and rolled only by its Roll button or Return), and dice clicked in the text of a
tome (see ReaderPane.rollRequested). They all end in DiceTray.roll(), which keeps the log
and shows the card. The panel's Adv. and Dis. switches say how d20s are rolled, from
either place.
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
    """What holding a key while clicking dice in a tome means: Shift is advantage on a
    d20 roll and a critical hit on anything else; Alt is disadvantage."""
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
    """The tray itself: the last roll, dice to gather, a box to type in, the Adv. and Dis.
    switches beside the Roll button, and the log.

    Nothing here rolls by being clicked except Roll (Return does the same): the dice
    buttons only add dice to the box, and a logged roll is put back in the box.
    """

    rollRequested = Signal(str)  # what is in the box, when Roll or Return is pressed
    modeChanged = Signal(str)  # dice.ADVANTAGE, dice.DISADVANTAGE or "" (neither)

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
            button.setToolTip(f"Add a d{sides} to the roll")
            button.setProperty("sides", sides)
            button.clicked.connect(self._die_clicked)
            quick.addWidget(button)
            self.quick[sides] = button
        self.field = QLineEdit(self)
        self.field.setPlaceholderText("2d6+3, 4d6kh3, d20+5…")
        self.field.setToolTip("The dice to roll: click the dice above or type them, then "
                              "press Return or Roll.\nkh3 keeps the highest three dice, kl1 "
                              "the lowest one.")
        self.field.setClearButtonEnabled(True)
        self.field.textEdited.connect(self._edited)
        self.field.textChanged.connect(self._text_changed)
        self.field.installEventFilter(self)
        self.advantage = self._switch(
            "Adv.", "diceAdvantage",
            "Advantage: roll the d20 twice and keep the higher.\nStays on until you click "
            "it again, for dice clicked in a tome as well.")
        self.disadvantage = self._switch(
            "Dis.", "diceDisadvantage",
            "Disadvantage: roll the d20 twice and keep the lower.\nStays on until you click "
            "it again, for dice clicked in a tome as well.")
        self.roll_button = QPushButton("Roll", self)
        self.roll_button.setObjectName("primary")
        self.roll_button.setToolTip("Roll the dice in the box (Return)")
        self.roll_button.setAutoDefault(False)
        self.roll_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.roll_button.setEnabled(False)
        self.roll_button.clicked.connect(self.roll_now)
        rolling = QHBoxLayout()
        rolling.setSpacing(6)
        rolling.addWidget(self.advantage)
        rolling.addWidget(self.disadvantage)
        rolling.addWidget(self.roll_button, 1)
        self.problem = QLabel("", self)
        self.problem.setObjectName("catalogueNote")
        self.problem.setWordWrap(True)
        self.problem.hide()
        self.log = QListWidget(self)
        self.log.setObjectName("diceLog")
        self.log.setToolTip("Double-click a roll to put it back in the box")
        self.log.itemDoubleClicked.connect(self._recall)
        self.clear = QPushButton("Clear", self)
        self.clear.setToolTip("Empty the log")
        self.clear.setAutoDefault(False)
        self.clear.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.clear.clicked.connect(self.clear_log)
        keys = QLabel("Click dice to add them, then Roll or press Return.", self)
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
        layout.addLayout(rolling)
        layout.addWidget(self.problem)
        layout.addWidget(self.log, 1)
        layout.addLayout(foot)
        self.setFixedSize(360, 510)
        self._mode = ""
        self._spent = False  # the box holds dice already rolled: the next die starts afresh

    def _switch(self, text: str, name: str, tip: str) -> QPushButton:
        button = QPushButton(text, self)
        button.setObjectName(name)
        button.setCheckable(True)
        button.setAutoDefault(False)
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)  # a click leaves the typing where it is
        button.setToolTip(tip)
        button.toggled.connect(self._switched)
        return button

    # -- advantage and disadvantage ----------------------------------------------------------

    def mode(self) -> str:
        """How d20 rolls are to be made just now: with advantage, disadvantage, or ""."""
        if self.advantage.isChecked():
            return dice.ADVANTAGE
        return dice.DISADVANTAGE if self.disadvantage.isChecked() else ""

    def _switched(self, on: bool) -> None:
        other = self.disadvantage if self.sender() is self.advantage else self.advantage
        if on:
            other.setChecked(False)  # one or the other, never both
        mode = self.mode()
        if mode != self._mode:
            self._mode = mode
            self.modeChanged.emit(mode)
        self.field.setFocus()

    # -- gathering dice and rolling them --------------------------------------------------------

    def _die_clicked(self) -> None:
        self.add_die(self.sender().property("sides"))

    def add_die(self, sides: int) -> None:
        """Put one more die in the box. Dice that were just rolled make way for it."""
        self.field.setText(dice.add_die("" if self._spent else self.field.text(), sides))
        self._spent = False
        self.complain("")
        self.field.setFocus()

    def _edited(self, _text: str) -> None:
        self._spent = False  # typed in by hand: the dice buttons add to it

    def _text_changed(self, text: str) -> None:
        self.roll_button.setEnabled(bool(text.strip()))

    def roll_now(self) -> None:
        """Ask for what is in the box to be rolled: the Roll button, or Return."""
        text = self.field.text().strip()
        if text:
            self.rollRequested.emit(text)
        self.field.setFocus()

    def spent(self) -> None:
        """The box's dice were rolled: Return rolls the same again, and typing or a dice
        button replaces them."""
        self._spent = True
        self.field.selectAll()

    def _recall(self, item) -> None:
        """Put a logged roll back in the box, to be changed or rolled again."""
        self.field.setText(item.data(ROLE).expression)
        self._spent = False
        self.complain("")
        self.field.setFocus()

    def eventFilter(self, watched, event) -> bool:
        if (watched is self.field and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)):
            self.roll_now()
            return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event) -> None:
        # Return anywhere else in the tray (the log, a button reached with Tab) rolls too.
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.roll_now()
        else:
            super().keyPressEvent(event)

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
        self.panel.modeChanged.connect(self._mode_changed)
        self.toast = QFrame(window)
        self.toast.setObjectName("diceToast")
        self.toast.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.card = RollCard(self.toast)
        inside = QVBoxLayout(self.toast)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.addWidget(self.card)
        self.toast.setFixedSize(360, 112)
        self.toast.hide()
        self.card.clicked.connect(self.open)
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

    def open(self) -> None:
        if self._on:
            self.button.setChecked(True)

    def _mode_changed(self, mode: str) -> None:
        """Show on the corner button that Adv. or Dis. is switched on: it also applies to
        dice clicked in a tome, when the tray itself may be shut."""
        self.button.setProperty("leaning", mode)
        style = self.button.style()
        style.unpolish(self.button)
        style.polish(self.button)
        self.button.setToolTip(f"Dice tray ({hint('Ctrl+R')})"
                               + (f"\nRolling d20s with {mode}" if mode else ""))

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

    def _asked(self, expression: str) -> None:
        if self.roll(expression, mode=self.panel.mode()) is not None:
            self.panel.spent()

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
        """Dice clicked in a tome's text. Choosing them there is the asking, so they roll
        at once: the way the tray's Adv. or Dis. switch says, unless a key is held to say
        otherwise."""
        label = rollable.label or ("Attack: to hit" if rollable.kind == "attack" else "")
        mode = mode_for(rollable.expression, modifiers) or self.panel.mode()
        self.roll(rollable.expression, label, source, mode)

