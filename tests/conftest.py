import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf  # noqa: E402
import pytest  # noqa: E402


def make_pdf(path, pages=6, width=400, height=600, title="Test Tome"):
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=width, height=height)
        page.insert_text((50, 80), f"Page {i + 1} of the test tome", fontsize=18)
        page.insert_text((50, 110), f"keyword-{i + 1} dragons hoard silver", fontsize=11)
        page.draw_rect(pymupdf.Rect(50, 140, width - 50, 320), color=(0.2, 0.3, 0.6),
                       fill=(0.7, 0.8, 0.95))
    if pages >= 4:
        doc.set_toc([[1, "First", 1], [1, "Second", 3], [2, "Second-A", 4]])
    doc.set_metadata({"title": title, "author": "A. Wyrm"})
    doc.save(path)
    doc.close()
    return path


# What each version of the catalogue added, by a word found only in the lines that added it.
ADDED_IN = {2: ("collapsed",), 3: ("text_pages", "page_labels"),
            4: ("contents_entries", "contents_fts", "saved_scopes")}


def schema_as_of(version: int) -> str:
    """The catalogue's tables as an older Bookwyrm made them: today's, without what later
    versions added."""
    from importlib import resources

    schema = resources.files("bookwyrm.db").joinpath("schema.sql").read_text("utf-8")
    later = [word for added, words in ADDED_IN.items() if added > version for word in words]
    return "\n".join(line for line in schema.splitlines()
                     if not any(word in line for word in later))


@pytest.fixture
def sample_pdf(tmp_path):
    return make_pdf(tmp_path / "sample.pdf")


@pytest.fixture(autouse=True)
def isolated_preferences(tmp_path_factory):
    """Give every test its own empty preferences, and never touch the real ones."""
    from PySide6.QtCore import QCoreApplication, QSettings

    folder = tmp_path_factory.mktemp("preferences")
    QCoreApplication.setOrganizationName("BookwyrmTests")
    QCoreApplication.setApplicationName("BookwyrmTests")
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(folder))
    yield
    QSettings().clear()
