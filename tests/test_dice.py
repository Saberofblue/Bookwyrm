"""The tabletop pack's dice: reading and rolling them, finding them in a page's text,
clicking them in the reader, and the dice tray."""

import random
import re

import pymupdf
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor

from bookwyrm import tabletop
from bookwyrm.db.repo import Library
from bookwyrm.pdf.session_client import DocumentSession
from bookwyrm.tabletop import dice
from bookwyrm.ui import prefs
from bookwyrm.ui.reader.reader_pane import ReaderPane
from bookwyrm.ui.tabletop.dice_tray import DiceTray, heading, mode_for
from bookwyrm.ui.theme import palette, theme

Shift, Alt, Plain = (Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.AltModifier,
                     Qt.KeyboardModifier.NoModifier)
Left = Qt.MouseButton.LeftButton


# -- reading and rolling -----------------------------------------------------------------------


@pytest.mark.parametrize("typed, read", [
    ("3d10 + 8", "3d10+8"), ("d20", "1d20"), ("2D6+1d4-1", "2d6+1d4-1"), ("d%", "1d100"),
    ("1d20 − 3", "1d20-3"), ("1d8–1", "1d8-1"), ("4d6kh3", "4d6kh3"),
    ("2d20kl1+5", "2d20kl1+5"), ("4d6k3", "4d6kh3"), ("+2+1d4", "2+1d4"),
    ("19d12 + 133", "19d12+133"), ("  2d6  +  3 ", "2d6+3"),
])
def test_dice_are_read_however_they_are_written(typed, read):
    assert dice.parse(typed).text == read


@pytest.mark.parametrize("typed", ["", "  ", "8", "2d", "d1", "0d6", "201d6", "1d1001", "2d6+",
                                   "2d6++1", "hello", "4d6kh5", "4d6kl0", "2d6 3", "d20d4"])
def test_what_is_not_dice_is_refused_with_a_reason(typed):
    with pytest.raises(dice.DiceError) as refused:
        dice.parse(typed)
    assert str(refused.value)


@pytest.mark.parametrize("had, sides, has", [
    ("", 6, "1d6"), ("  ", 100, "1d100"), ("1d6", 6, "2d6"), ("d20 + 5", 20, "2d20+5"),
    ("2d6+3", 8, "2d6+1d8+3"), ("2+1d4", 6, "2+1d4+1d6"), ("2d6+", 4, "2d6+1d4"),
    ("1d8 −", 6, "1d8 −1d6"), ("5", 6, "5+1d6"), ("4d6kh3", 6, "4d6kh3+1d6"),
    ("1d20-1d4", 4, "1d20-1d4+1d4"), ("200d6", 6, "200d6"), ("hello", 6, "hello+1d6"),
])
def test_a_die_is_added_to_what_is_already_written(had, sides, has):
    assert dice.add_die(had, sides) == has


def test_dice_gathered_one_at_a_time_can_always_be_rolled():
    written = ""
    for sides in (20, 4, 6, 8, 10, 12, 100, 6, 6, 20):
        written = dice.add_die(written, sides)
    assert written == "2d20+1d4+3d6+1d8+1d10+1d12+1d100"
    assert dice.parse(written).text == written
    full = "+".join(f"1d{sides}" for sides in range(2, 2 + dice.MAX_TERMS))
    assert dice.add_die(full, 100) == full  # no room for another kind of die


def test_rolls_add_up_and_stay_within_the_dice():
    rng = random.Random(42)
    for _ in range(300):
        made = dice.roll("3d10+8", rng)
        (tens, eight) = made.parts
        assert len(tens.dice) == 3 and all(1 <= value <= 10 for value in tens.dice)
        assert made.total == sum(tens.dice) + 8 and eight.subtotal == 8
        assert 11 <= made.total <= 38 and made.natural is None and made.mode == ""
    made = dice.roll("1d20-3", random.Random(1), label="DEX: Save", source="Rules, p. 4")
    assert made.total == made.parts[0].dice[0] - 3 and made.natural == made.parts[0].dice[0]
    assert (made.label, made.source, made.expression) == ("DEX: Save", "Rules, p. 4", "1d20-3")
    assert made.breakdown == f"{made.parts[0].dice[0]}-3"
    assert set(dice.roll("1d2", random.Random(n)).total for n in range(40)) == {1, 2}


def test_keeping_the_highest_or_lowest_dice():
    made = dice.roll("4d6kh3", random.Random(5))
    values, kept = made.parts[0].dice, made.parts[0].kept
    assert sum(kept) == 3 and made.total == sum(sorted(values)[1:])
    dropped = [v for v, k in zip(values, kept, strict=True) if not k]
    assert dropped == [min(values)] and made.breakdown.endswith(f" [{min(values)}]")
    low = dice.roll("2d20kl1", random.Random(5))
    assert low.total == min(low.parts[0].dice) and low.natural == low.total


def test_advantage_disadvantage_and_critical_hits():
    for seed in range(30):
        high = dice.roll("1d20+7", random.Random(seed), mode=dice.ADVANTAGE)
        low = dice.roll("1d20+7", random.Random(seed), mode=dice.DISADVANTAGE)
        pair = high.parts[0].dice
        assert len(pair) == 2 and low.parts[0].dice == pair  # the same two dice
        assert high.total == max(pair) + 7 and low.total == min(pair) + 7
        assert high.natural == max(pair) and low.natural == min(pair)
        assert high.expression == "1d20+7" and high.mode == dice.ADVANTAGE
    critical = dice.roll("3d10+8", random.Random(1), mode=dice.CRITICAL)
    assert len(critical.parts[0].dice) == 6 and critical.total == sum(critical.parts[0].dice) + 8
    assert critical.expression == "3d10+8" and critical.mode == dice.CRITICAL
    # a mode that does not fit the dice is ignored
    assert dice.roll("3d10+8", random.Random(1), mode=dice.ADVANTAGE).mode == ""
    assert dice.roll("1d20+7", random.Random(1), mode=dice.CRITICAL).mode == ""
    assert len(dice.roll("2d20", random.Random(1), mode=dice.ADVANTAGE).parts[0].dice) == 2


# -- finding dice in a page's text ---------------------------------------------------------------


def words_of(*lines):
    """Lines of text as the reader's word boxes: 6 points to a character, 14 to a line."""
    words = []
    for number, line in enumerate(lines):
        x = 50.0
        for position, text in enumerate(line.split(" ")):
            width = 6.0 * len(text)
            words.append((x, 100.0 + 14 * number, x + width, 110.0 + 14 * number, text, 0,
                          number, position))
            x += width + 6.0
    return words


def found_in(*lines):
    return [(r.kind, r.expression) for r in dice.find_rollables(words_of(*lines))]


def test_written_out_dice_and_attack_bonuses_are_found():
    assert found_in("Hit Points 16 (3d8 + 3)", "Speed 30 ft., fly 30 ft.") == [("dice", "3d8+3")]
    assert found_in("Bite. Melee Weapon Attack: +13 to hit, reach 10 ft., one target.",
                    "Hit: 24 (3d10 + 8) piercing damage plus 7 (2d6) fire damage.") == [
        ("attack", "1d20+13"), ("dice", "3d10+8"), ("dice", "2d6")]
    assert found_in("Roll a d20 and add 1d4 − 1, then 2d6+1d4+2 on a d%.") == [
        ("dice", "1d20"), ("dice", "1d4-1"), ("dice", "2d6+1d4+2"), ("dice", "1d100")]
    assert found_in("Ranged Spell Attack: −2 to hit") == [("attack", "1d20-2")]
    assert found_in("D4 Passion", "1 Arcane Hunger") == [("dice", "1d4")]  # a table's die


def test_text_that_only_looks_like_dice_is_left_alone():
    assert found_in("A 3D model of the grid10 and the add20 rule, 2d or not 2d.",
                    "He paid 10 gp and had 5 hit points, +3 from armour.",
                    "See page 12d and room D, or call 555d1234x.",
                    "The DC 21 Strength saving throw; x2d6y is not dice.") == []
    assert found_in("It deals 3d8", "+ 5 damage on the next line.") == [("dice", "3d8")]
    assert dice.find_rollables([]) == []


def test_a_rollable_sits_on_the_dice_themselves():
    (found,) = dice.find_rollables(words_of("Hit Points 16 (3d8 + 3) and more"))
    paren = next(word for word in words_of("Hit Points 16 (3d8 + 3) and more")
                 if word[4] == "(3d8")
    closing = next(word for word in words_of("Hit Points 16 (3d8 + 3) and more")
                   if word[4] == "3)")
    x0, y0, x1, y1 = found.rect
    assert paren[0] < x0 < paren[0] + 7 and closing[2] - 7 < x1 < closing[2]  # not the brackets
    assert (y0, y1) == (100.0, 110.0)
    assert found.tip.startswith("Roll 3d8+3") and "critical" in found.tip
    attack = dice.find_rollables(words_of("Attack: +4 to hit, reach 5 ft."))[0]
    plus = next(word for word in words_of("Attack: +4 to hit, reach 5 ft.") if word[4] == "+4")
    assert attack.rect == (plus[0], plus[1], plus[2], plus[3]) and "advantage" in attack.tip
    labelled = dice.Rollable((0, 0, 1, 1), "1d20+7", "save", "CON: Save")
    assert labelled.tip.startswith("CON: Save: roll 1d20+7")  # what a stat-block reader adds


# -- the dice tray ---------------------------------------------------------------------------------


@pytest.fixture
def tray(qtbot):
    from PySide6.QtWidgets import QMainWindow

    window = QMainWindow()
    qtbot.addWidget(window)
    window.resize(1000, 700)
    window.show()
    made = DiceTray(window)
    made.rng = random.Random(3)
    return made


def test_keys_held_choose_how_dice_are_rolled():
    assert mode_for("1d20+5", Plain) == "" and mode_for("1d20+5", Shift) == dice.ADVANTAGE
    assert mode_for("1d20+5", Alt) == dice.DISADVANTAGE
    assert mode_for("2d6+3", Shift) == dice.CRITICAL and mode_for("2d6+3", Alt) == ""
    assert mode_for("not dice", Shift) == ""
    assert heading(dice.Roll("CON: Check", "1d20+7", "", (), 17)) == ("CON", "CHECK")
    assert heading(dice.Roll("", "2d6", dice.CRITICAL, (), 7)) == ("ROLL", "CRITICAL")
    assert heading(dice.Roll("Bite: to hit", "1d20+4", dice.ADVANTAGE, (), 9)) == (
        "BITE", "TO HIT, ADVANTAGE")


def test_a_roll_is_shown_on_a_card_and_kept_in_the_log(tray, qtbot):
    assert not tray.toast.isVisible() and not tray.panel.isVisible()
    with qtbot.waitSignal(tray.rolled) as told:
        made = tray.roll("1d20+7", "CON: Check", "Rules, p. 4")
    assert told.args == [made] and made.total == made.parts[0].dice[0] + 7
    assert tray.toast.isVisible() and tray.card.roll is made
    assert tray.panel.log.count() == 1
    assert tray.panel.log.item(0).text().startswith(f"{made.total}    1d20+7")
    assert "CON: Check" in tray.panel.log.item(0).text() and "Rules, p. 4" in tray.panel.log.item(
        0).text()

    tray.button.click()  # open the tray: the log takes over from the card
    assert tray.panel.isVisible() and not tray.toast.isVisible()
    assert tray.panel.card.roll is made
    tray.roll("2d6+3")
    assert tray.panel.log.count() == 2 and not tray.toast.isVisible()
    assert tray.panel.log.item(0).data(Qt.ItemDataRole.UserRole).expression == "2d6+3"
    # double-clicking a logged roll puts it back in the box; it is Return that rolls it
    tray.panel.log.itemDoubleClicked.emit(tray.panel.log.item(1))
    assert tray.panel.field.text() == "1d20+7" and tray.panel.log.count() == 2
    qtbot.keyClick(tray.panel.field, Qt.Key.Key_Return)
    assert tray.panel.log.count() == 3
    assert tray.panel.log.item(0).data(Qt.ItemDataRole.UserRole).expression == "1d20+7"

    assert tray.roll("2 swords") is None  # not dice: said in the tray, nothing logged
    assert "not dice" in tray.panel.problem.text() and not tray.panel.problem.isHidden()
    assert tray.panel.log.count() == 3
    tray.panel.field.setText("d8")
    qtbot.keyClick(tray.panel.field, Qt.Key.Key_Enter)  # the number pad's key
    assert tray.panel.log.count() == 4 and tray.panel.problem.isHidden()
    tray.panel.clear.click()
    assert tray.panel.log.count() == 0 and tray.panel.card.roll is None
    tray.toggle()
    assert not tray.panel.isVisible()


def test_dice_buttons_gather_dice_and_only_roll_or_return_rolls_them(tray, qtbot):
    tray.button.click()
    panel = tray.panel
    assert not panel.roll_button.isEnabled()  # nothing in the box yet
    qtbot.keyClick(panel.field, Qt.Key.Key_Return)
    for sides in (6, 6, 8):
        qtbot.mouseClick(panel.quick[sides], Left)
    assert panel.field.text() == "2d6+1d8" and panel.roll_button.isEnabled()
    assert panel.log.count() == 0 and panel.card.roll is None  # gathered, not rolled
    qtbot.mouseClick(panel.quick[20], Left, Shift)  # no key makes a dice button roll
    assert panel.field.text() == "2d6+1d8+1d20" and panel.log.count() == 0

    qtbot.mouseClick(panel.roll_button, Left)
    made = panel.card.roll
    assert made.expression == "2d6+1d8+1d20" and made.mode == "" and 4 <= made.total <= 40
    assert panel.log.count() == 1 and panel.field.text() == "2d6+1d8+1d20"
    qtbot.keyClick(panel.field, Qt.Key.Key_Return)  # Return rolls the same again
    assert panel.log.count() == 2 and panel.card.roll is not made
    qtbot.mouseClick(panel.quick[20], Left)  # dice already rolled make way for new ones
    assert panel.field.text() == "1d20" and panel.log.count() == 2
    qtbot.keyClicks(panel.field, "+5")
    qtbot.mouseClick(panel.quick[4], Left)  # typed in by hand: the buttons add to it
    assert panel.field.text() == "1d20+1d4+5"
    qtbot.keyClick(panel.log, Qt.Key.Key_Return)  # Return rolls from anywhere in the tray
    assert panel.log.count() == 3 and panel.card.roll.expression == "1d20+1d4+5"
    qtbot.keyClicks(panel.field, "d4")  # typing replaces dice already rolled
    assert panel.field.text() == "d4"
    qtbot.mouseClick(panel.quick[4], Left)
    assert panel.field.text() == "2d4"

    panel.field.setText("2 swords")
    qtbot.mouseClick(panel.roll_button, Left)
    assert "not dice" in panel.problem.text() and panel.log.count() == 3
    qtbot.mouseClick(panel.quick[6], Left)  # not rolled, so it is added to
    assert panel.field.text() == "2 swords+1d6" and panel.problem.isHidden()
    panel.field.clear()
    assert not panel.roll_button.isEnabled()
    panel.grab()  # the card, switches and log can be drawn


def test_adv_and_dis_are_switches_in_green_and_red(tray, qtbot):
    tray.button.click()
    panel = tray.panel
    assert (panel.advantage.text(), panel.disadvantage.text()) == ("Adv.", "Dis.")
    assert panel.mode() == "" and not tray.button.property("leaning")
    with qtbot.waitSignal(panel.modeChanged) as told:
        qtbot.mouseClick(panel.advantage, Left)
    assert told.args == [dice.ADVANTAGE] and panel.mode() == dice.ADVANTAGE
    assert tray.button.property("leaning") == dice.ADVANTAGE
    assert "advantage" in tray.button.toolTip()
    assert panel.log.count() == 0  # switching it on rolls nothing

    qtbot.mouseClick(panel.quick[20], Left)
    qtbot.mouseClick(panel.roll_button, Left)
    made = panel.card.roll
    assert made.mode == dice.ADVANTAGE and made.total == max(made.parts[0].dice)
    assert len(made.parts[0].dice) == 2 and "advantage" in panel.log.item(0).text()
    qtbot.keyClick(panel.field, Qt.Key.Key_Return)
    assert panel.card.roll.mode == dice.ADVANTAGE  # it stays on until switched off

    qtbot.mouseClick(panel.disadvantage, Left)  # one or the other, never both
    assert not panel.advantage.isChecked() and panel.mode() == dice.DISADVANTAGE
    assert tray.button.property("leaning") == dice.DISADVANTAGE
    qtbot.keyClick(panel.field, Qt.Key.Key_Return)
    made = panel.card.roll
    assert made.mode == dice.DISADVANTAGE and made.total == min(made.parts[0].dice)
    panel.field.setText("2d6+3")
    qtbot.keyClick(panel.field, Qt.Key.Key_Return)
    assert panel.card.roll.mode == ""  # only a d20 is rolled twice

    qtbot.mouseClick(panel.disadvantage, Left)  # off again
    assert panel.mode() == "" and not tray.button.property("leaning")
    assert "advantage" not in tray.button.toolTip()
    panel.field.setText("d20")
    qtbot.keyClick(panel.field, Qt.Key.Key_Return)
    assert panel.card.roll.mode == "" and len(panel.card.roll.parts[0].dice) == 1

    sheet = theme.stylesheet()
    green = QColor(re.search(r"QPushButton#diceAdvantage \{\s*color: (#\w+)", sheet).group(1))
    red = QColor(re.search(r"QPushButton#diceDisadvantage \{\s*color: (#\w+)", sheet).group(1))
    assert (green.name(), red.name()) == (palette.GREEN_400, palette.RED_400)
    assert green.green() > max(green.red(), green.blue()) + 40
    assert red.red() > max(red.green(), red.blue()) + 100


def test_dice_clicked_in_a_tome_roll_at_once_the_way_the_switches_say(tray, qtbot):
    attack = dice.Rollable((0, 0, 1, 1), "1d20+5", "attack")
    damage = dice.Rollable((0, 0, 1, 1), "2d6+3", "dice")
    tray.roll_rollable(attack, Plain, "Bestiary, p. 1")  # the tray is shut; it rolls anyway
    assert tray.card.roll.mode == "" and tray.panel.log.count() == 1
    tray.panel.disadvantage.setChecked(True)
    tray.roll_rollable(attack, Plain)
    assert tray.card.roll.mode == dice.DISADVANTAGE and tray.card.roll.label == "Attack: to hit"
    tray.roll_rollable(attack, Shift)  # a key held says otherwise, for that roll
    assert tray.card.roll.mode == dice.ADVANTAGE
    tray.roll_rollable(damage, Plain)
    assert tray.card.roll.mode == ""
    tray.roll_rollable(damage, Shift)
    assert tray.card.roll.mode == dice.CRITICAL
    assert tray.panel.field.text() == "" and tray.panel.log.count() == 5  # the box is left alone


def test_the_tray_keeps_to_the_corner_and_goes_when_switched_off(tray, qtbot):
    window = tray.window
    assert tray.button.isVisible()
    assert tray.button.geometry().right() < window.width() - 20
    assert tray.button.geometry().bottom() < window.height()
    window.resize(1300, 900)
    qtbot.waitUntil(lambda: tray.button.geometry().right() > 1200, timeout=2000)
    tray.roll("1d6")
    assert tray.toast.geometry().right() < tray.button.geometry().left()
    tray.card.clicked.emit()  # clicking the card opens the tray
    assert tray.panel.isVisible()
    tray.set_enabled(False)
    assert not tray.button.isVisible() and not tray.panel.isVisible()
    assert tray.roll("1d6") is None and not tray.is_enabled()
    tray.toggle()
    assert not tray.panel.isVisible()
    tray.set_enabled(True)
    assert tray.button.isVisible()


# -- dice in the text of a tome --------------------------------------------------------------------


def monster_pdf(path):
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page(width=500, height=600)
        page.insert_text((60, 100), "Bite. Melee Weapon Attack: +5 to hit, reach 5 ft.",
                         fontsize=12)
        page.insert_text((60, 130), "Hit: 10 (2d6 + 3) piercing damage.", fontsize=12)
        page.insert_text((60, 190), "Plain words with no dice in them at all.", fontsize=12)
    doc.set_metadata({"title": "Bestiary"})
    doc.save(path)
    doc.close()
    return path


@pytest.fixture
def pane(qtbot, tmp_path):
    session = DocumentSession(str(monster_pdf(tmp_path / "monsters.pdf")))
    made = ReaderPane(session)
    qtbot.addWidget(made)
    made.resize(1100, 760)
    made.show()
    qtbot.waitUntil(made.view.is_idle, timeout=15000)
    made.view.set_zoom(1.0)
    qtbot.waitUntil(lambda: 0 in made.view.hotspots, timeout=15000)
    yield made
    made.detach_library()
    session.close()


def at(view, page, point: QPointF):
    return view.mapFromScene(view._items[page].pos() + point)


def test_dice_in_a_tome_are_marked_and_roll_when_clicked(pane, qtbot):
    view = pane.view
    spots = view.hotspots[0]
    assert [(p.kind, p.expression) for _rect, p in spots] == [("attack", "1d20+5"),
                                                             ("dice", "2d6+3")]
    attack, damage = (rect.center() for rect, _payload in spots)
    view._hover(at(view, 0, attack))
    assert view.viewport().cursor().shape() == Qt.CursorShape.PointingHandCursor
    assert view.hot_spot == (0, 0)
    view._hover(at(view, 0, QPointF(100, 400)))  # empty paper
    assert view.hot_spot is None
    assert view.viewport().cursor().shape() == Qt.CursorShape.IBeamCursor

    with qtbot.waitSignal(pane.rollRequested) as asked:
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=at(view, 0, attack))
    rollable, modifiers, source = asked.args
    assert rollable.expression == "1d20+5" and modifiers == Plain and source == "Bestiary, p. 1"
    with qtbot.waitSignal(pane.rollRequested) as asked:
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Shift,
                         pos=at(view, 0, damage))
    assert asked.args[0].expression == "2d6+3" and asked.args[1] & Shift

    # dragging across dice selects the text instead of rolling
    with qtbot.assertNotEmitted(pane.rollRequested, wait=200):
        start = at(view, 0, damage)
        qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
        qtbot.mouseMove(view.viewport(), pos=at(view, 0, damage + QPointF(40, 2)))
        qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton,
                           pos=at(view, 0, damage + QPointF(80, 3)))
    view.viewport().grab()  # the outlines can be drawn


def test_dice_are_not_marked_when_the_tabletop_pack_is_off(pane, qtbot):
    view = pane.view
    assert tabletop.enabled() and view.hotspot_finder is not None
    prefs.put("tabletop/enabled", False)
    pane.apply_preferences()
    assert view.hotspot_finder is None and view.hotspots == {}
    centre = at(view, 0, QPointF(300, 96))
    with qtbot.assertNotEmitted(pane.rollRequested, wait=200):
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=centre)
    prefs.put("tabletop/enabled", True)
    pane.apply_preferences()
    qtbot.waitUntil(lambda: len(view.hotspots.get(0, [])) == 2, timeout=15000)


def test_the_window_rolls_clicked_dice_and_settings_switch_the_pack(qtbot, tmp_path):
    from bookwyrm.ui.main_window import MainWindow
    from bookwyrm.ui.settings import SettingsDialog

    library = Library(tmp_path / "lib")
    try:
        window = MainWindow(library)
        qtbot.addWidget(window)
        window.show()
        window.dice.rng = random.Random(2)
        assert window.dice.button.isVisible() and window._tabletop_menu.menuAction().isVisible()
        opened = window.open_path(str(monster_pdf(tmp_path / "monsters.pdf")))
        qtbot.waitUntil(lambda: 0 in opened.view.hotspots, timeout=15000)
        opened.rollRequested.emit(opened.view.hotspots[0][0][1], Plain, "Bestiary, p. 1")
        made = window.dice.card.roll
        assert made.expression == "1d20+5" and made.label == "Attack: to hit"
        assert made.source == "Bestiary, p. 1" and window.dice.toast.isVisible()

        dialog = SettingsDialog(library, window)
        dialog.tabletopChanged.connect(window._apply_tabletop)
        assert dialog.tabletop.isChecked()
        dialog.tabletop.click()  # switch the pack off
        assert not prefs.get("tabletop/enabled")
        assert not window.dice.button.isVisible() and not window.dice.toast.isVisible()
        assert not window._tabletop_menu.menuAction().isVisible()
        assert opened.view.hotspot_finder is None
        dialog.tabletop.click()
        assert window.dice.button.isVisible() and opened.view.hotspot_finder is not None
        window.release_library()
    finally:
        library.close()
