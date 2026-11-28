"""The tabletop pack: tools for people who use Bookwyrm for role-playing games.

Everything specific to tabletop games lives here (and in ui/tabletop), behind one switch
in Settings, so that Bookwyrm with the switch off is a plain library for any PDFs.

    dice.py    dice expressions: reading them, rolling them, finding them in page text
"""

from __future__ import annotations


def enabled() -> bool:
    """Is the tabletop pack switched on? (Settings > Tabletop tools.)"""
    from bookwyrm.ui import prefs

    return bool(prefs.get("tabletop/enabled"))
