"""Quick Lookup: one box, from anywhere in Bookwyrm, that finds a heading or a page.

Type a few letters and it lists, first, the contents entries (headings) that match in
your tomes, then the best page of each tome whose text matches. Return opens the
chosen one; Ctrl+Return (⌘ on a Mac) pins it to a Study Table instead, for gathering
pages before a session. It can be kept to a saved choice of tomes ("My 5e core books"),
made in the Card Catalogue's "Search in" picker.
"""

from __future__ import annotations

import html

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from bookwyrm.db.repo import Library
from bookwyrm.ui import prefs
from bookwyrm.ui.extras import search_scope
from bookwyrm.ui.extras.card_catalogue import find_needle, snippet_html
from bookwyrm.ui.keys import hint
from bookwyrm.ui.theme import icons, palette

ROLE = Qt.ItemDataRole.UserRole
HEADINGS, PAGES = 7, 7  # how many of each are listed
NEW_TABLE = "Quick Lookup"  # the Study Table made for pins when there is none to choose


class QuickLookup(QFrame):
    openRequested = Signal(int, int, str)  # book id, 0-based page, text to highlight there
    pinRequested = Signal(int, int, str, int)  # book id, page, a name for the pin, table id

    def __init__(self, library: Library, parent=None):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("quickLookup")
        self.library = library
        self.field = QLineEdit(self)
        self.field.setPlaceholderText("Look up a heading or some words…")
        self.field.addAction(icons.icon("magnifying-glass"),
                             QLineEdit.ActionPosition.LeadingPosition)
        self.field.setMinimumHeight(40)
        self.field.installEventFilter(self)
        self.scope_box = QComboBox(self)
        self.scope_box.setToolTip("Look in every tome, or in a choice of tomes you saved in "
                                  "the Card Catalogue's “Search in”")
        self.scope_box.activated.connect(self._scope_chosen)
        self.results = QListWidget(self)
        self.results.setObjectName("lookupResults")
        self.results.setIconSize(QSize(20, 20))
        self.results.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results.itemClicked.connect(lambda _item: self.open_current())
        self.status = QLabel("", self)
        self.status.setObjectName("subheading")
        self.table_box = QComboBox(self)
        self.table_box.setToolTip("The Study Table that pinned pages go to")
        self.table_box.activated.connect(
            lambda _index: prefs.put("lookup/table", self.table_box.currentData() or 0))
        self.pin_button = QPushButton("Pin", self)
        self.pin_button.setToolTip(f"Pin the chosen page to the Study Table "
                                   f"({hint('Ctrl+Return')})")
        self.pin_button.clicked.connect(self.pin_current)
        self.open_button = QPushButton("Open", self)
        self.open_button.setObjectName("primary")
        self.open_button.setToolTip("Open the chosen page (Return)")
        self.open_button.clicked.connect(self.open_current)
        for button in (self.pin_button, self.open_button):
            button.setAutoDefault(False)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self.field, 1)
        top.addWidget(self.scope_box)
        foot = QHBoxLayout()
        foot.setSpacing(8)
        foot.addWidget(self.status, 1)
        foot.addWidget(QLabel("Pin to", self))
        foot.addWidget(self.table_box)
        foot.addWidget(self.pin_button)
        foot.addWidget(self.open_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(8)
        layout.addLayout(top)
        layout.addWidget(self.results, 1)
        layout.addLayout(foot)
        self.resize(680, 470)

        self._timer = QTimer(self, singleShot=True, interval=120)
        self._timer.timeout.connect(self.refresh)
        self.field.textChanged.connect(lambda _text: self._timer.start())

    # -- showing ----------------------------------------------------------------------------

    def open_over(self, window) -> None:
        """Show the box near the top of `window`, ready to type in."""
        self._list_scopes()
        self._list_tables()
        self.status.setText("")
        self.field.selectAll()
        self.refresh()
        corner = window.mapToGlobal(QPoint(max(0, (window.width() - self.width()) // 2), 90))
        self.move(corner)
        self.show()
        self.field.setFocus()

    def _list_scopes(self) -> None:
        self.scope_box.clear()
        self.scope_box.addItem("In every tome", 0)
        for saved in self.library.saved_scopes():
            self.scope_box.addItem(f"In {saved.name}", saved.id)
        self.scope_box.setCurrentIndex(max(0, self.scope_box.findData(prefs.get("lookup/scope"))))

    def _list_tables(self) -> None:
        self.table_box.clear()
        tables = self.library.tables()
        for table in tables:
            self.table_box.addItem(table.name, table.id)
        if not tables:
            self.table_box.addItem(f"a new table, “{NEW_TABLE}”", 0)
        self.table_box.setCurrentIndex(max(0, self.table_box.findData(prefs.get("lookup/table"))))

    def _scope_chosen(self, _index: int) -> None:
        prefs.put("lookup/scope", self.scope_box.currentData() or 0)
        self.refresh()

    def _books(self) -> set[int] | None:
        """The tomes to look in; None for all of them."""
        saved = self.library.saved_scope(self.scope_box.currentData() or 0)
        if saved is None:
            return None
        scope = search_scope.still_valid(self.library, search_scope.scope_from(saved))
        return search_scope.books_in(self.library, scope) if scope else set()

    # -- looking up -------------------------------------------------------------------------

    def refresh(self) -> None:
        self._timer.stop()
        self.results.clear()
        query = self.field.text().strip()
        if len(query) < 2:
            self._enable(False)
            return
        library, books = self.library, self._books()
        titles = {book.id: book.title for book in library.all_books()}
        for heading in library.find_headings(query, books, HEADINGS):
            if heading.book_id not in titles:
                continue
            under = (f' <span style="color:{palette.SILVER_500}">in '
                     f"{html.escape(heading.parent)}</span>" if heading.parent else "")
            self._add("scroll-unfurled", f"<b>{html.escape(heading.title)}</b>{under}",
                      heading.book_id, heading.page, titles[heading.book_id],
                      ("heading", heading.book_id, heading.page, heading.title, ""))
        tomes = [tome for tome in library.search_tomes(query, books, per_tome=1)
                 if tome.book_id in titles][:PAGES]
        excerpts = library.snippets(query, [tome.best.rowid for tome in tomes])
        for tome in tomes:
            hit = tome.best
            more = f" · {tome.total:,} pages mention it" if tome.total > 1 else ""
            self._add("open-book", snippet_html(excerpts.get(hit.rowid, "")), tome.book_id,
                      hit.page, titles[tome.book_id] + more,
                      ("page", tome.book_id, hit.page, query, find_needle(query, hit.phrase)))
        if self.results.count():
            self.results.setCurrentRow(0)
            self.status.setText("")
        else:
            self.status.setText(f"Nothing found for “{query}”.")
        self._enable(self.results.count() > 0)

    def _add(self, icon: str, line: str, book_id: int, page: int, where: str, data) -> None:
        item = QListWidgetItem(self.results)
        item.setIcon(icons.icon(icon))
        item.setData(ROLE, data)
        item.setSizeHint(QSize(0, 48))
        label = QLabel(
            f'<div style="white-space:nowrap">{line}</div>'
            f'<div style="white-space:nowrap; color:{palette.FROST_300}; font-size:13px">'
            f"{html.escape(where)} · p. {html.escape(self.library.printed_page(book_id, page))}"
            "</div>")
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        label.setContentsMargins(4, 0, 8, 0)
        self.results.setItemWidget(item, label)

    def _enable(self, on: bool) -> None:
        self.open_button.setEnabled(on)
        self.pin_button.setEnabled(on)

    def chosen(self):
        """The row that Return acts on: (kind, book id, page, name for a pin, needle)."""
        item = self.results.currentItem()
        return item.data(ROLE) if item is not None else None

    # -- acting -----------------------------------------------------------------------------

    def open_current(self) -> None:
        data = self.chosen()
        if data is not None:
            _kind, book_id, page, _name, needle = data
            self.close()
            self.openRequested.emit(book_id, page, needle)

    def pin_current(self) -> None:
        """Pin the chosen page and stay open, so several can be gathered in a row."""
        data = self.chosen()
        if data is None:
            return
        _kind, book_id, page, name, _needle = data
        self.pinRequested.emit(book_id, page, name, self.table_box.currentData() or 0)
        self.status.setText(f"Pinned “{name}” to {self.table_box.currentText()}.")
        self.field.setFocus()

    def eventFilter(self, watched, event) -> bool:
        if watched is self.field and event.type() == QEvent.Type.KeyPress:
            key, count = event.key(), self.results.count()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up) and count:
                step = 1 if key == Qt.Key.Key_Down else -1
                self.results.setCurrentRow((self.results.currentRow() + step) % count)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if self._timer.isActive():
                    self.refresh()  # Return pressed before the list caught up with typing
                if event.modifiers() & (Qt.KeyboardModifier.ControlModifier
                                        | Qt.KeyboardModifier.MetaModifier):
                    self.pin_current()
                else:
                    self.open_current()
                return True
        return super().eventFilter(watched, event)
