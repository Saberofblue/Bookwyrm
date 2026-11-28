"""What Bookwyrm calls the corners of its library.

By default they carry library names (Card Catalogue, Returns Cart). A switch in Settings
gives them plain names that say what they do instead (Search Text, Unorganized). Every
place that shows one of these names asks here, so the two never mix.
"""

from __future__ import annotations

from bookwyrm.ui import prefs

LIBRARY = {
    "catalogue": "Card Catalogue", "desk": "Reading Desk", "cart": "Returns Cart",
    "stacks": "The Stacks", "commonplace": "Commonplace Book",
}
PLAIN = {
    "catalogue": "Search Text", "desk": "Recent", "cart": "Unorganized",
    "stacks": "All Tomes", "commonplace": "Excerpts",
}


def plain() -> bool:
    return bool(prefs.get("sidebar/plain_names"))


def name(key: str) -> str:
    """The name as a label: "Returns Cart", or "Unorganized"."""
    return (PLAIN if plain() else LIBRARY)[key]


def the(key: str) -> str:
    """The name as it reads inside a sentence: "the Returns Cart", or “Unorganized”."""
    if plain():
        return f"“{PLAIN[key]}”"
    label = LIBRARY[key]
    return "the " + (label[4:] if label.startswith("The ") else label)


def The(key: str) -> str:  # noqa: N802  (the capital is the point)
    """The same at the start of a sentence: "The Returns Cart", or “Unorganized”."""
    told = the(key)
    return told if plain() else told[0].upper() + told[1:]


def other(key: str) -> str:
    """The name this goes by under the other setting, for a hint."""
    return (LIBRARY if plain() else PLAIN)[key]
