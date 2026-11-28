"""Quick Lookup: the stored contents of tomes, saved choices of where to look, and the box."""

import itertools
import sqlite3

import pymupdf
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from bookwyrm.db import database
from bookwyrm.db.repo import Library, LibraryError
from bookwyrm.library import worker
from bookwyrm.library.importer import Importer
from bookwyrm.ui import prefs
from bookwyrm.ui.extras import search_scope
from bookwyrm.ui.extras.quick_lookup import NEW_TABLE, ROLE, QuickLookup
from bookwyrm.ui.extras.search_scope import Scope, ScopePicker, scope_of
from conftest import make_pdf, schema_as_of

Checked = Qt.CheckState.Checked


@pytest.fixture
def library(tmp_path):
    lib = Library(tmp_path / "lib")
    yield lib
    lib.close()


_numbers = itertools.count(1)


def add_tome(library, title, contents=(), pages=(), place_id=None, pdf=False):
    number = next(_numbers)  # never reused, even after a tome is removed
    book = library.add_book(title=title, author="", filename=f"t{number}.pdf",
                            sha256=f"hash{number}", page_count=max(1, len(pages)), file_size=1)
    library.mark_ready(book.id)
    if pdf:
        library.book_dir(book.id).mkdir(parents=True)
        make_pdf(library.book_file(book), pages=6)
    library.add_page_text(book.id, list(enumerate(pages)))
    library.set_indexed(book.id)
    library.set_contents(book.id, contents)
    if place_id is not None:
        library.place_book(book.id, place_id)
    return library.book(book.id)


@pytest.fixture
def shelves(library):
    core = library.add_place("bookcase", "Core")
    extra = library.add_place("bookcase", "Extras")
    rules = add_tome(library, "Rulebook", [
        (1, "Chapter 9: Combat", 180), (2, "Making an Attack", 190), (2, "Grappling", 194),
        (2, "Grappling and Shoving", 195), (1, "Appendix A: Conditions", 290),
        (2, "Grappled", 291)],
        ["A page about grappling a dragon.", "Rules for a saving throw."], core.id)
    monsters = add_tome(library, "Bestiary", [(1, "Dragons", 80), (2, "Red Dragon", 97),
                                              (1, "Grapple Monsters", 120)],
                        ["The red dragon makes a saving throw. Dragon, dragon."], extra.id)
    return dict(core=core, extra=extra, rules=rules, monsters=monsters)


# -- contents ---------------------------------------------------------------------------------


def test_contents_are_kept_with_the_heading_each_stands_under(library, shelves):
    rules = shelves["rules"]
    assert library.book(rules.id).contents_entries == 6
    found = library.find_headings("grappling")
    assert [(h.title, h.page, h.level, h.parent) for h in found[:2]] == [
        ("Grappling", 194, 2, "Chapter 9: Combat"),  # the heading that is the word comes first
        ("Grappling and Shoving", 195, 2, "Chapter 9: Combat")]
    assert {h.title for h in found} >= {"Grappled", "Grapple Monsters"}  # same word, other forms
    assert all(h.title.lower().startswith("grap") for h in library.find_headings("grap"))
    assert [h.title for h in library.find_headings("red drag")] == ["Red Dragon"]
    assert [h.parent for h in library.find_headings("grappled")][:1] == ["Appendix A: Conditions"]
    assert library.find_headings("basilisk") == [] and library.find_headings("  ") == []
    assert len(library.find_headings("grap", limit=2)) == 2


def test_headings_can_be_limited_to_some_tomes_and_follow_the_tome(library, shelves):
    rules, monsters = shelves["rules"].id, shelves["monsters"].id
    assert {h.book_id for h in library.find_headings("grap")} == {rules, monsters}
    assert {h.book_id for h in library.find_headings("grap", [monsters])} == {monsters}
    assert library.find_headings("grap", set()) == []
    library.set_contents(monsters, [(1, "Wyverns", 5), (3, "Deep One", 6), (1, "", 7),
                                    (1, "No page", -1)])  # read again: replaced, junk dropped
    assert library.book(monsters).contents_entries == 2
    assert {h.book_id for h in library.find_headings("grap")} == {rules}
    assert [(h.title, h.parent) for h in library.find_headings("deep")] == [("Deep One", "Wyverns")]
    library.delete_book(rules)
    assert library.find_headings("grap") == []
    empty = add_tome(library, "Pamphlet")
    assert library.book(empty.id).contents_entries == 0  # read, and found to list nothing
    assert library.books_without_contents() == []


def test_a_version_three_catalogue_is_upgraded_for_contents_and_saved_choices(tmp_path):
    root = tmp_path / "old"
    (root / "books").mkdir(parents=True)
    con = sqlite3.connect(root / "bookwyrm.db")
    con.executescript(schema_as_of(3))
    con.execute("""INSERT INTO books (id, title, filename, sha256, page_count, added_at, ready,
                                      indexed, text_pages)
                   VALUES (1, 'Old Tome', 'x.pdf', 'h1', 3, '2026-11-14', 1, 1, 3)""")
    con.execute("INSERT INTO pages_fts (text, book_id, page) VALUES ('A dragon.', 1, 0)")
    con.execute("PRAGMA user_version = 3")
    con.commit()
    con.close()
    library = Library(root)
    assert library.db.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION == 4
    assert [b.title for b in library.books_without_contents()] == ["Old Tome"]
    assert library.book(1).text_pages == 3 and library.book(1).contents_entries is None
    library.set_contents(1, [(1, "Chapter One", 0)])
    assert [h.title for h in library.find_headings("chapter")] == ["Chapter One"]
    assert library.save_scope("Mine", books=[1]).books == (1,)
    library.close()
    kept = sqlite3.connect(root / database.BACKUP_NAME)
    assert kept.execute("PRAGMA user_version").fetchone()[0] == 3  # the copy from before
    kept.close()


def test_the_import_helper_reads_a_tomes_contents(qtbot, library, tmp_path):
    source = make_pdf(tmp_path / "guide.pdf", pages=6)  # contents: First, Second, Second-A
    assert worker.tome_facts(pymupdf, str(source)) == {
        "labels": None, "contents": [(1, "First", 0), (1, "Second", 2), (2, "Second-A", 3)]}
    importer = Importer(library)
    try:
        with qtbot.waitSignal(importer.batchFinished, timeout=30000) as finished:
            importer.import_files([source])
        qtbot.waitUntil(lambda: not importer.busy(), timeout=30000)
        book_id = finished.args[0]["added"][0]
        assert library.book(book_id).contents_entries == 3
        assert [(h.title, h.page, h.parent) for h in library.find_headings("second")] == [
            ("Second", 2, ""), ("Second-A", 3, "Second")]
        with library.db:  # as in a library made before contents were kept
            library.db.execute("DELETE FROM contents_fts")
            library.db.execute("UPDATE books SET contents_entries = NULL")
        assert len(library.books_without_contents()) == 1
        importer.resume()
        qtbot.waitUntil(lambda: not importer.busy(), timeout=30000)
        assert library.books_without_contents() == []
        assert len(library.find_headings("second")) == 2 and library.book(book_id).indexed
    finally:
        importer.close()


# -- saved choices of where to look ----------------------------------------------------------------


def test_choices_are_saved_under_a_name(library, shelves):
    heard = []
    library.subscribe(heard.append)
    core, rules = shelves["core"].id, shelves["rules"].id
    first = library.save_scope("  My   core books ", places=[core])
    assert (first.name, first.places, first.books, first.cart) == ("My core books", (core,), (),
                                                                    False)
    library.save_scope("Loose ends", books=[rules], cart=True)
    again = library.save_scope("my CORE books", places=[core], books=[rules])  # same name
    assert again.id == first.id and again.books == (rules,) and again.name == "my CORE books"
    assert [s.name for s in library.saved_scopes()] == ["Loose ends", "my CORE books"]
    assert library.saved_scope(first.id).books == (rules,) and library.saved_scope(999) is None
    assert search_scope.scope_from(again) == scope_of(places=[core], books=[rules])
    for bad in (dict(name="", places=[core]), dict(name="Nothing")):
        with pytest.raises(LibraryError):
            library.save_scope(**bad)
    library.delete_scope(first.id)
    assert [s.name for s in library.saved_scopes()] == ["Loose ends"]
    assert heard.count("scopes") == 4


def test_the_picker_saves_recalls_and_forgets_choices(qtbot, library, shelves):
    picker = ScopePicker(library)
    qtbot.addWidget(picker)
    picker.rebuild(Scope())
    assert picker.saved.itemText(0) == "No saved choices yet" and not picker.saved.isEnabled()
    picker.save_name.setText("Core only")
    assert not picker.save_button.isEnabled()  # nothing is ticked yet
    rows = {row.text(0): row for row in picker._rows()}
    rows["Core"].setCheckState(0, Checked)
    assert picker.save_button.isEnabled()
    picker.save_button.click()
    assert [s.name for s in library.saved_scopes()] == ["Core only"]
    assert picker.saved.currentText() == "Core only" and picker.save_name.text() == ""
    assert picker.remove_saved.isEnabled()

    picker.set_scope(Scope())
    picker.rebuild()
    assert picker.saved.currentIndex() == 0  # nothing ticked: no saved choice is showing
    with qtbot.waitSignal(picker.changed, timeout=2000):
        picker.saved.setCurrentIndex(1)
        picker.saved.activated.emit(1)
    assert picker.scope() == scope_of(places=[shelves["core"].id])
    picker.rebuild()
    assert picker.saved.currentText() == "Core only"  # recognised from what is ticked

    picker.save_name.setText("   ")
    picker._save()
    assert "needs a name" in picker.save_problem.text() and not picker.save_problem.isHidden()
    picker.remove_saved.click()
    assert library.saved_scopes() == [] and picker.saved.currentIndex() == 0


# -- the box ---------------------------------------------------------------------------------------


@pytest.fixture
def lookup(qtbot, library, shelves):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(1000, 700)
    host.show()
    box = QuickLookup(library, host)
    box.open_over(host)
    yield box  # `host` must outlive the test: the box is its child
    box.close()


def rows(box):
    return [box.results.item(i).data(ROLE) for i in range(box.results.count())]


def test_headings_come_first_then_the_best_page_of_each_tome(lookup, shelves):
    rules, monsters = shelves["rules"].id, shelves["monsters"].id
    assert lookup.results.count() == 0 and not lookup.open_button.isEnabled()
    lookup.field.setText("dragon")
    lookup.refresh()
    found = rows(lookup)
    assert [(kind, book, page) for kind, book, page, _name, _needle in found] == [
        ("heading", monsters, 80), ("heading", monsters, 97),
        ("page", monsters, 0), ("page", rules, 0)]
    assert found[0][3] == "Dragons" and found[2][3] == "dragon" and found[2][4] == "dragon"
    assert lookup.results.currentRow() == 0 and lookup.open_button.isEnabled()
    lookup.field.setText("basilisk")
    lookup.refresh()
    assert lookup.results.count() == 0 and "Nothing found for “basilisk”" in lookup.status.text()
    assert not lookup.pin_button.isEnabled()
    lookup.field.setText("d")
    lookup.refresh()
    assert lookup.results.count() == 0


def test_return_opens_and_control_return_pins(qtbot, library, lookup, shelves):
    monsters = shelves["monsters"].id
    table = library.add_table("Session 12")
    lookup.open_over(lookup.parentWidget())
    assert lookup.table_box.currentText() == "Session 12"
    lookup.field.setText("dragon")  # Return arrives before the list has caught up
    with qtbot.waitSignal(lookup.pinRequested) as pinned:
        qtbot.keyClick(lookup.field, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert pinned.args == [monsters, 80, "Dragons", table.id]
    assert lookup.isVisible() and "Pinned “Dragons” to Session 12" in lookup.status.text()
    qtbot.keyClick(lookup.field, Qt.Key.Key_Down)
    qtbot.keyClick(lookup.field, Qt.Key.Key_Down)
    assert lookup.results.currentRow() == 2
    qtbot.keyClick(lookup.field, Qt.Key.Key_Up)
    with qtbot.waitSignal(lookup.openRequested) as opened:
        qtbot.keyClick(lookup.field, Qt.Key.Key_Return)
    assert opened.args == [monsters, 97, ""] and not lookup.isVisible()  # a heading: no words
    lookup.open_over(lookup.parentWidget())
    lookup.results.setCurrentRow(2)
    with qtbot.waitSignal(lookup.openRequested) as opened:
        lookup.open_button.click()
    assert opened.args == [monsters, 0, "dragon"]


def test_lookup_can_be_kept_to_a_saved_choice_and_remembers_it(library, lookup, shelves):
    rules = shelves["rules"].id
    saved = library.save_scope("Core books", places=[shelves["core"].id])
    lookup.open_over(lookup.parentWidget())
    assert [lookup.scope_box.itemText(i) for i in range(lookup.scope_box.count())] == [
        "In every tome", "In Core books"]
    lookup.field.setText("dragon")
    lookup.scope_box.setCurrentIndex(1)
    lookup.scope_box.activated.emit(1)
    assert {book for _kind, book, *_rest in rows(lookup)} == {rules}
    assert prefs.get("lookup/scope") == saved.id
    lookup.close()
    lookup.open_over(lookup.parentWidget())
    assert lookup.scope_box.currentText() == "In Core books"  # remembered
    library.delete_scope(saved.id)
    lookup.open_over(lookup.parentWidget())
    assert lookup.scope_box.currentText() == "In every tome"
    assert lookup.table_box.currentText() == f"a new table, “{NEW_TABLE}”"
    assert lookup.table_box.currentData() == 0


def test_the_window_opens_and_pins_what_is_looked_up(qtbot, tmp_path):
    from bookwyrm.ui.main_window import MainWindow

    library = Library(tmp_path / "lib")
    try:
        book = add_tome(library, "Guide", [(1, "Second", 2)], ["A dragon here."] * 6, pdf=True)
        window = MainWindow(library)
        qtbot.addWidget(window)
        window.show()
        window.quick_lookup()
        box = window._lookup
        assert box.isVisible()
        box.field.setText("second")
        box.refresh()
        said = []
        window.library_page.message.connect(said.append)
        with qtbot.waitSignal(window.library_page.catalogue.pinner.pinned, timeout=30000):
            box.pin_current()  # no Study Table exists yet: one is made
        table = library.tables()[0]
        assert table.name == NEW_TABLE and prefs.get("lookup/table") == table.id
        pin = library.pins(table.id)[0]
        assert (pin.book_id, pin.page, pin.label) == (book.id, 2, "Second") and pin.thumb
        assert said == [f"Pinned page 3 of “Guide” to “{NEW_TABLE}”."]
        box.open_current()
        assert not box.isVisible()
        qtbot.waitUntil(lambda: window.current_pane() is not None, timeout=15000)
        assert window.current_pane().book_id == book.id
        window.release_library()
        window.quick_lookup()  # the library has been let go of: nothing happens
    finally:
        library.close()
