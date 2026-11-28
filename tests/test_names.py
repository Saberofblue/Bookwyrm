"""The names of the library's corners: its own (Card Catalogue…) or plain ones (Search Text…)."""

import pytest
from PySide6.QtCore import Qt

from bookwyrm.db.repo import Library
from bookwyrm.ui import names, prefs
from bookwyrm.ui.extras import search_scope
from bookwyrm.ui.extras.search_scope import scope_of
from bookwyrm.ui.library.bookcase_tree import KEY_ROLE
from bookwyrm.ui.main_window import MainWindow
from bookwyrm.ui.settings import SettingsDialog


@pytest.fixture
def window(qtbot, tmp_path):
    library = Library(tmp_path / "lib")
    made = MainWindow(library)
    qtbot.addWidget(made)
    made.show()
    yield made
    made.release_library()
    library.close()


def sidebar(window) -> dict[str, tuple[str, str]]:
    """The built-in entries of the sidebar: key -> (what it is called, its hint)."""
    tree = window.library_page.tree
    found = {}
    for index in range(tree.topLevelItemCount()):
        item = tree.topLevelItem(index)
        key = item.data(0, KEY_ROLE)
        if key and key[0] == "virtual":
            found[key[1]] = (item.text(0), item.toolTip(0))
    return found


def test_both_sets_of_names():
    assert not names.plain()
    assert names.name("catalogue") == "Card Catalogue" and names.the("cart") == "the Returns Cart"
    assert names.the("stacks") == "the Stacks" and names.The("stacks") == "The Stacks"
    assert names.The("commonplace") == "The Commonplace Book"
    assert names.other("desk") == "Recent"
    prefs.put("sidebar/plain_names", True)
    assert names.plain()
    assert [names.name(key) for key in names.PLAIN] == [
        "Search Text", "Recent", "Unorganized", "All Tomes", "Excerpts"]
    assert names.the("cart") == "“Unorganized”" and names.The("commonplace") == "“Excerpts”"
    assert names.other("desk") == "Reading Desk"
    assert set(names.PLAIN) == set(names.LIBRARY)


def test_the_sidebar_and_everything_that_names_its_corners_follow_the_switch(window, qtbot):
    library, page = window.library, window.library_page
    assert {key: label for key, (label, _tip) in sidebar(window).items()} == names.LIBRARY
    assert window._search_action.text() == "Search the Card Catalo&gue…"
    page.show_key(("virtual", "cart"))
    assert page.heading.text() == "Returns Cart"
    assert search_scope.describe(library, scope_of(cart=True)) == "the Returns Cart"
    assert page.commonplace.hint.text().startswith("The Commonplace Book is blank.")

    dialog = SettingsDialog(library, window)
    dialog.namesChanged.connect(window._apply_names)
    assert not dialog.plain_names.isChecked() and "Unorganized" in dialog.plain_names.text()
    dialog.plain_names.click()  # takes effect at once
    assert prefs.get("sidebar/plain_names")
    shown = sidebar(window)
    assert {key: label for key, (label, _tip) in shown.items()} == names.PLAIN
    assert "“Card Catalogue”" in shown["catalogue"][1]  # the hint keeps the library's name
    assert shown["catalogue"][1].startswith("Search the text of every tome")
    assert page.heading.text() == "Unorganized"  # the page that was showing
    assert window._search_action.text() == "Search &Text in Every Tome…"
    assert search_scope.describe(library, scope_of(cart=True)) == "“Unorganized”"
    assert page.commonplace.hint.text().startswith("“Excerpts” is blank.")
    for key, label in names.PLAIN.items():
        if key in ("catalogue", "commonplace", "desk", "stacks"):
            page.show_key(("virtual", key))
            assert page.heading.text() == label
    page.show_key(("virtual", "catalogue"))
    assert page.catalogue.summary.text()  # the search page still works under its plain name

    dialog.plain_names.click()  # and back
    assert {key: label for key, (label, _tip) in sidebar(window).items()} == names.LIBRARY
    assert page.heading.text() == "Card Catalogue"
    assert window.library_page.tree.currentItem().data(0, KEY_ROLE) == ("virtual", "catalogue")
    assert Qt.ItemFlag.ItemIsEditable not in window.library_page.tree.currentItem().flags()
