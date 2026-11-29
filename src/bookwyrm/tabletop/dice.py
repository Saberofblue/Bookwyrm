"""Dice: reading an expression such as "3d10 + 8", rolling it, and finding such
expressions in the text of a page. Qt-free.

Rollables
    A Rollable is something on a page that can be clicked to roll: where it is, what to
    roll, and, when known, what the roll is for. find_rollables() finds the ones that
    any text gives away by itself: dice written out ("3d10 + 8") and attack bonuses
    ("+13 to hit"). It cannot know that a bare "+7" is a Constitution save; that takes
    something that understands the layout of a stat block. Such a reader, when there is
    one, only has to produce Rollables with their `label` filled in ("CON: Save",
    "Bite: damage"); the reader view and the dice tray take them from there unchanged.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

MAX_DICE, MAX_SIDES, MAX_TERMS = 200, 1000, 12
ADVANTAGE, DISADVANTAGE, CRITICAL = "advantage", "disadvantage", "critical"
_MINUS = "-−–—"  # hyphen, minus sign, en dash, em dash: PDFs use them all


class DiceError(ValueError):
    """Why some text is not dice that can be rolled, phrased for the user."""


@dataclass(frozen=True)
class Term:
    """One part of an expression: some dice, or a plain number (sides == 0)."""

    sign: int  # +1 or -1
    count: int  # how many dice; for a plain number, the number itself
    sides: int
    keep: int = 0  # 0 = all dice; n > 0 = the highest n; n < 0 = the lowest n

    @property
    def text(self) -> str:
        if not self.sides:
            return str(self.count)
        kept = f"kh{self.keep}" if self.keep > 0 else f"kl{-self.keep}" if self.keep else ""
        return f"{self.count}d{self.sides}{kept}"


@dataclass(frozen=True)
class Expression:
    terms: tuple[Term, ...]

    @property
    def text(self) -> str:
        """The expression written the usual way: "3d10+8"."""
        written = ""
        for index, term in enumerate(self.terms):
            sign = "-" if term.sign < 0 else "+" if index else ""
            written += sign + term.text
        return written

    def d20(self) -> Term | None:
        """The single d20 this expression turns on, if it is that kind of roll."""
        found = [term for term in self.terms if term.sides == 20]
        return found[0] if len(found) == 1 and found[0].count == 1 and not found[0].keep else None


_TERM = re.compile(r"(\d*)d(\d+|%)(?:(kh|kl|k)(\d+))?|(\d+)", re.IGNORECASE)


def parse(text: str) -> Expression:
    """Read "2d6+3", "d20 - 1", "4d6kh3", "d%". Raises DiceError for anything else."""
    compact = str(text).strip()
    for dash in _MINUS[1:]:
        compact = compact.replace(dash, "-")
    compact = re.sub(r"\s*([+-])\s*", r"\1", compact)  # spaces belong round the signs only
    if not compact:
        raise DiceError("There is nothing to roll.")
    if re.search(r"\s", compact):
        raise DiceError(f"“{text}” is not dice that can be rolled.")
    terms: list[Term] = []
    position, sign = 0, 1
    if compact[0] in "+-":
        sign, position = (-1 if compact[0] == "-" else 1), 1
    while True:
        match = _TERM.match(compact, position)
        if match is None or match.end() == position:
            raise DiceError(f"“{text}” is not dice that can be rolled.")
        count, sides, keeping, kept, number = match.groups()
        if number is not None:
            terms.append(Term(sign, int(number), 0))
        else:
            many = int(count) if count else 1
            faces = 100 if sides == "%" else int(sides)
            if not 1 <= many <= MAX_DICE or not 2 <= faces <= MAX_SIDES:
                raise DiceError(f"Dice from 1d2 to {MAX_DICE}d{MAX_SIDES} can be rolled.")
            keep = 0
            if keeping:
                keep = int(kept) * (-1 if keeping.lower() == "kl" else 1)
                if not 1 <= abs(keep) <= many:
                    raise DiceError(f"“{text}” keeps more dice than it rolls.")
            terms.append(Term(sign, many, faces, keep))
        position = match.end()
        if position == len(compact):
            break
        if compact[position] not in "+-" or len(terms) >= MAX_TERMS:
            raise DiceError(f"“{text}” is not dice that can be rolled.")
        sign = -1 if compact[position] == "-" else 1
        position += 1
    if not any(term.sides for term in terms):
        raise DiceError(f"“{text}” has no dice in it.")
    return Expression(tuple(terms))


def add_die(text: str, sides: int) -> str:
    """`text` with one more die of `sides` sides, for gathering dice a click at a time:
    "" gives "1d6", "1d6" gives "2d6", and a d8 added to "2d6+3" gives "2d6+1d8+3".
    Text that is not dice yet (half typed) simply has the die written after it."""
    die = f"1d{sides}"
    written = str(text).strip()
    if not written:
        return die
    if written[-1] in "+" + _MINUS:
        return written + die
    try:
        terms = list(parse(written).terms)
    except DiceError:
        return f"{written}+{die}"
    for index, term in enumerate(terms):
        if term.sides == sides and term.sign > 0 and not term.keep:
            if term.count >= MAX_DICE:
                return written
            terms[index] = Term(1, term.count + 1, sides)
            return Expression(tuple(terms)).text
    if len(terms) >= MAX_TERMS:
        return written
    after = max(index for index, term in enumerate(terms) if term.sides) + 1
    terms.insert(after, Term(1, 1, sides))  # dice before the plain numbers, as written
    return Expression(tuple(terms)).text


@dataclass(frozen=True)
class Rolled:
    """How one term came out."""

    term: Term
    dice: tuple[int, ...]  # every die rolled, in the order rolled (empty for a number)
    kept: tuple[bool, ...]  # which of them count
    subtotal: int  # with the term's sign applied


@dataclass(frozen=True)
class Roll:
    label: str  # what the roll is for ("CON: Check"), or ""
    expression: str  # as asked for: "1d20+7"
    mode: str  # "", ADVANTAGE, DISADVANTAGE or CRITICAL
    parts: tuple[Rolled, ...]
    total: int
    source: str = ""  # where it was rolled from ("Monster Manual, p. 166"), or ""

    @property
    def natural(self) -> int | None:
        """The face showing on the d20, when the roll is one d20 plus or minus numbers
        (so that a natural 20 or 1 can be pointed out)."""
        d20s = [part for part in self.parts if part.term.sides == 20]
        if len(d20s) != 1 or sum(d20s[0].kept) != 1:
            return None
        return next(value for value, kept in zip(d20s[0].dice, d20s[0].kept, strict=True)
                    if kept)

    @property
    def breakdown(self) -> str:
        """The dice and numbers that make the total: "(4+6+2)+8"; dice that were rolled
        but do not count follow in brackets: "17+7 [5]"."""
        written, dropped = "", []
        for index, part in enumerate(self.parts):
            sign = "-" if part.term.sign < 0 else "+" if index else ""
            if not part.term.sides:
                written += f"{sign}{part.term.count}"
                continue
            kept = [str(v) for v, k in zip(part.dice, part.kept, strict=True) if k]
            dropped += [str(v) for v, k in zip(part.dice, part.kept, strict=True) if not k]
            written += sign + ("+".join(kept) if len(kept) == 1 else f"({'+'.join(kept)})")
        return written + (f" [{', '.join(dropped)}]" if dropped else "")


def roll(expression, rng=random, label: str = "", mode: str = "", source: str = "") -> Roll:
    """Roll an Expression (or text to parse as one).

    With ADVANTAGE or DISADVANTAGE, a roll that turns on one d20 rolls two and keeps the
    higher or lower. With CRITICAL, every die is rolled twice over (a critical hit's
    damage). A mode that does not apply to the expression is ignored.
    """
    parsed = expression if isinstance(expression, Expression) else parse(expression)
    asked = parsed.text
    d20 = parsed.d20()
    if mode in (ADVANTAGE, DISADVANTAGE) and d20 is not None:
        keep = 1 if mode == ADVANTAGE else -1
        terms = tuple(Term(t.sign, 2, 20, keep) if t is d20 else t for t in parsed.terms)
    elif mode == CRITICAL and d20 is None:
        terms = tuple(Term(t.sign, min(MAX_DICE, t.count * 2), t.sides, t.keep * 2)
                      if t.sides else t for t in parsed.terms)
    else:
        terms, mode = parsed.terms, ""
    parts = []
    for term in terms:
        if not term.sides:
            parts.append(Rolled(term, (), (), term.sign * term.count))
            continue
        dice = tuple(rng.randint(1, term.sides) for _ in range(term.count))
        kept = [True] * len(dice)
        if term.keep:
            order = sorted(range(len(dice)), key=lambda i: dice[i], reverse=term.keep > 0)
            for index in order[abs(term.keep):]:
                kept[index] = False
        subtotal = term.sign * sum(v for v, k in zip(dice, kept, strict=True) if k)
        parts.append(Rolled(term, dice, tuple(kept), subtotal))
    return Roll(label, asked, mode, tuple(parts), sum(part.subtotal for part in parts), source)


# -- finding dice in the text of a page ---------------------------------------------------


@dataclass(frozen=True)
class Rollable:
    rect: tuple[float, float, float, float]  # x0, y0, x1, y1 on the page, in points
    expression: str  # what to roll: "3d10+8", "1d20+13"
    kind: str  # "dice" (written-out dice) or "attack" (a bonus "to hit"); more to come
    label: str = ""  # what the roll is for, when known ("Bite: to hit"); see the module note

    @property
    def tip(self) -> str:
        what = f"{self.label}: roll {self.expression}" if self.label else f"Roll {self.expression}"
        extra = ("Shift-click for advantage, Alt-click for disadvantage"
                 if parse(self.expression).d20() is not None
                 else "Shift-click to roll it as a critical hit (twice the dice)")
        return f"{what}\n{extra}"


_SIGN = f"[+{_MINUS}]"
_DICE = re.compile(
    r"(?<![A-Za-z0-9])\d{0,3}[dD](?:\d{1,4}|%)"
    rf"(?:\s*{_SIGN}\s*(?:\d{{0,3}}[dD](?:\d{{1,4}}|%)|\d{{1,4}}(?![dD\d])))*"
    r"(?![A-Za-z0-9])")
_TO_HIT = re.compile(rf"(?<![\w.])({_SIGN})\s?(\d{{1,2}})(?=\s+to\s+hit\b)")


def _lines(words):
    """Group a page's words (x0, y0, x1, y1, text, block, line, n) into lines of text,
    remembering where in the line each word sits."""
    lines: dict[tuple, list] = {}
    for word in words:
        lines.setdefault((word[5], word[6]), []).append(word)
    for members in lines.values():
        members.sort(key=lambda word: word[7])
        text, spans = "", []
        for word in members:
            if text:
                text += " "
            spans.append((len(text), len(text) + len(word[4]), word))
            text += word[4]
        yield text, spans


def _box(spans, start: int, end: int):
    """The rectangle around characters start..end of a line, trimmed inside the first and
    last word by how far along the word the characters are."""
    x0 = y0 = x1 = y1 = None
    for first, last, word in spans:
        if last <= start or first >= end:
            continue
        width, length = word[2] - word[0], max(1, last - first)
        left = word[0] + width * (max(start, first) - first) / length
        right = word[0] + width * (min(end, last) - first) / length
        x0 = left if x0 is None else min(x0, left)
        x1 = right if x1 is None else max(x1, right)
        y0 = word[1] if y0 is None else min(y0, word[1])
        y1 = word[3] if y1 is None else max(y1, word[3])
    return None if x0 is None else (x0, y0, x1, y1)


def find_rollables(words) -> list[Rollable]:
    """The dice a page's text gives away: written-out dice and bonuses "to hit"."""
    found: list[Rollable] = []
    for text, spans in _lines(words):
        if "d" not in text.lower() and "hit" not in text:
            continue
        for match in _DICE.finditer(text):
            try:
                expression = parse(match.group(0)).text
            except DiceError:
                continue
            box = _box(spans, match.start(), match.end())
            if box is not None:
                found.append(Rollable(box, expression, "dice"))
        for match in _TO_HIT.finditer(text):
            sign = "+" if match.group(1) == "+" else "-"
            box = _box(spans, match.start(), match.end())
            if box is not None:
                found.append(Rollable(box, f"1d20{sign}{int(match.group(2))}", "attack"))
    return found
