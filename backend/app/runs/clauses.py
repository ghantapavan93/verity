"""Where the sentences and clauses of contract text begin and end, and which lead-in a list item inherits: what the
checks that read a verified quote against its own clause stand on (`app.runs.status`, policy-v23).

Until policy-v23 a clause ended at any full stop, semicolon or colon with a space after it, and a negation before such
an edge governed nothing past it. An abbreviation therefore ended the clause that "shall not" opened: "Supplier shall
not, e.g. by its carriers, be liable for lost profits" was read as two clauses, and kept its pass quoted whole under
"Supplier is liable for lost profits"; so did "shall not, as provided in Sec. 4 hereof, be liable". A list cut its items
off their lead-in: "(a) sublicense …" after "Customer shall not:" and "(iii) consequential damages" after "shall not be
liable for (i) …; (ii) …;" were each a clause with no negation (review 5, 2026-12-06).

A small tokenizer, not a parser:

- A full stop after an abbreviation that introduces, cites or qualifies what follows ("e.g.", "i.e.", "viz.", "cf.",
  "Sec.", "Art.", "No. 7", "U.S.") ends nothing. After one that may also end a sentence ("etc.", "Inc.", "Ltd.", "Co.")
  it ends one only when a capitalised word that is not itself an abbreviation follows. A full stop with a lower-case
  word after it ends nothing ("claims, liabilities, demands. losses, damages"), and neither does a list marker's ("i.
  Contact"). A decimal or a section number ("1.5%", "4.2") has no space after its stop, and never ended a clause.
- A colon introduces a list when a list marker follows it, or its lead-in ends with "the following", "as follows", a
  modal or a negation ("Customer shall not:"). Every item after it inherits the lead-in, to the end of the list.
- A clause that opens an inline list ("shall not be liable for (i) delays …;") makes its words before the first marker a
  stem, which every later item after a semicolon inherits ("(ii) …; or (iii) …").

What this does not read is in docs/LIMITATIONS.md: a sentence that starts with a lower-case word after a full stop is
read as part of the one before, and so is one after an abbreviation that never ends a sentence ("… in the U.S. The
Buyer …").
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

# Abbreviations whose full stop introduces, cites or qualifies what follows, and never ends a sentence in a contract.
# fmt: off
_NEVER_ENDS = frozenset({
    "e.g", "i.e", "viz", "cf", "incl", "esp", "approx", "sec", "secs", "art", "arts", "para", "paras", "subpara",
    "cl", "sch", "exh", "nos", "pp", "vol", "ch", "fig", "vs", "mr", "mrs", "ms", "dr", "st", "attn", "u.s", "u.k",
    "e.u", "u.s.a", "n.a", "s.a", "dept",
})
# Abbreviations whose full stop may also end a sentence: it does when a capitalised word follows ("… duties, etc. The
# Buyer"), unless that word is itself an abbreviation ("Northwind Trading Co. Ltd.").
_MAY_END = frozenset({
    "etc", "inc", "ltd", "co", "corp", "llc", "llp", "plc", "bros", "seq", "al", "a.m", "p.m", "min", "max", "no",
})
# fmt: on
_ABBREVIATIONS = _NEVER_ENDS | _MAY_END
_TOKEN_BEFORE = re.compile(r"(?:[A-Za-z]\.)*[A-Za-z]+$|\d+$")
_WORD_AFTER = re.compile(r"\s*([A-Za-z](?:[A-Za-z]*\.?)*)")
# A list marker: "(a)", "(iv)", "(2)", "a.", "iii.", "2)". Roman numerals up to xxxix, a single letter, or a number.
_MARK = r"(?:(?=[ivx])x{0,3}(?:ix|iv|v?i{0,3})|[a-z]|\d{1,3})"
_MARKER = re.compile(_MARK, re.IGNORECASE)
_STARTS_WITH_MARKER = re.compile(rf"\s*(?:(?:and|or)\s+)?(?:\({_MARK}\)|{_MARK}[.)])(?=\s)", re.IGNORECASE)
# The first marker of an inline list, inside the clause that opens it: "liable for (i) delays".
_FIRST_INLINE_MARKER = re.compile(r"(?<=\S)\s+\((?:i|a|1)\)\s", re.IGNORECASE)
# How a lead-in that introduces a list ends, before its colon.
_LEAD_IN_END = re.compile(
    r"(?:\bthe\s+following|\bas\s+follows|\b(?:shall|will|may|must|can|cannot|not|never|agrees?\s+to|undertakes?\s+to|"
    r"is|are|include|includes|including|excluded|exclude|excludes)\b)\s*$",
    re.IGNORECASE,
)
# Every place a clause may end: a stop, semicolon or colon with a space or the end after it, a line break, or a comma
# that joins another statement ("Supplier does not warrant the goods, and the Buyer shall inspect them": the negation is
# the first statement's).
_MARKS = re.compile(r"[.;:!?](?=\s|$)|\n+|,\s+(?:and|but|or|while|whereas)\b", re.IGNORECASE)
# The words an aside set off by commas opens with: "shall, whether in contract or tort, and regardless of any notice
# given, be liable". A ", and" that opens such an aside, closed by a comma before the clause goes on, joins no new
# statement.
# fmt: off
ASIDE_OPENERS = frozenset({
    "whether", "regardless", "irrespective", "notwithstanding", "including", "even", "and", "or", "nor", "but",
    "in", "under", "for", "at", "by", "on", "upon", "with", "without", "as", "to", "of", "from", "after", "before",
    "during", "within", "if", "when", "where", "unless", "except", "save", "subject", "other", "any", "either", "however",
    "howsoever", "whatsoever", "otherwise", "directly", "indirectly", "jointly", "severally", "individually", "alone",
    "e.g", "i.e", "viz", "cf", "incl", "namely", "see", "per",
})  # fmt: skip
_A_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)?")

EdgeKind = Literal["stop", "semicolon", "colon", "line", "join"]


@dataclass(frozen=True)
class Edge:
    """Where a clause ends: ``text[start:end]`` is the mark (a stop, a semicolon, a colon, line breaks or a joining
    comma and its word), with any line breaks right after it."""

    start: int
    end: int
    kind: EdgeKind


@dataclass(frozen=True)
class Clause:
    """``text[start:end]``, its edge mark included; ``stem``, the lead-in a list item inherits, as a span of text."""

    start: int
    end: int
    stem: tuple[int, int] | None = None


def _is_marker(before: str, token: re.Match[str]) -> bool:
    """Whether the word before a full stop is a list marker: "i." after a colon, a semicolon, a line break, "or" or
    "and", or at the start."""
    if not _MARKER.fullmatch(token.group(0)):
        return False
    lead = before[: token.start()]
    if lead and not lead[-1].isspace():
        return False
    lead = lead.rstrip(" \t")
    return not lead or lead[-1] in ":;\n" or re.search(r"\b(?:or|and)$", lead, re.IGNORECASE) is not None


def _ends_sentence(text: str, at: int) -> bool:
    """Whether the full stop at ``at`` ends a sentence."""
    before, rest = text[:at], text[at + 1 :]
    following = re.match(r"\s*(\S)", rest)
    if following is None:
        return True
    token = _TOKEN_BEFORE.search(before)
    word = token.group(0).lower() if token else ""
    if token is not None and _is_marker(before, token):
        return False
    if word in _NEVER_ENDS:
        return False
    after = following.group(1)
    if word == "no" and (after.isdigit() or after == "#"):
        return False  # "No. 7": the mark of a number
    if after.islower():
        return False
    if word in _MAY_END:
        next_word = _WORD_AFTER.match(rest)
        return next_word is not None and next_word.group(1)[0].isupper() and next_word.group(1).lower().rstrip(".") not in _ABBREVIATIONS
    return True


def _opens_an_aside(text: str, after: int) -> bool:
    """Whether the words after a joining comma ("…, and regardless of any notice given, be liable") are an aside: they
    open with an aside word and a comma closes them before the clause goes on."""
    rest = text[after:]
    opener = _A_WORD.match(rest.lstrip())
    closing = re.match(r"[^,.;:!?\n]*,\s*\S", rest)
    return opener is not None and opener.group(0).lower() in ASIDE_OPENERS and closing is not None


def edges(text: str) -> list[Edge]:
    """Where each clause of ``text`` ends, in order. A mark with only spaces or line breaks before the next one is one
    edge with it ("shall not:" and the line break after it)."""
    found: list[Edge] = []
    for mark in _MARKS.finditer(text):
        written = mark.group(0)
        kind: EdgeKind
        if written == ".":
            if not _ends_sentence(text, mark.start()):
                continue
            kind = "stop"
        elif written in "!?":
            kind = "stop"
        elif written == ";":
            kind = "semicolon"
        elif written == ":":
            kind = "colon"
        elif written.startswith("\n"):
            kind = "line"
        else:
            if _opens_an_aside(text, mark.end()):
                continue
            kind = "join"
        if found and not text[found[-1].end : mark.start()].strip() and (kind == "line" or found[-1].kind == "line"):
            previous = found.pop()
            kind = previous.kind if previous.kind != "line" else kind
            found.append(Edge(previous.start, mark.end(), kind))
            continue
        found.append(Edge(mark.start(), mark.end(), kind))
    return found


def _starts_with_marker(text: str) -> bool:
    return _STARTS_WITH_MARKER.match(text) is not None


def clauses(text: str) -> list[Clause]:
    """``text`` cut at its edges (`edges`), with the lead-in or stem each list item inherits. Clauses with no words are
    left out."""
    found = edges(text)
    spans: list[tuple[int, int, Edge | None]] = []
    begins = 0
    for mark in found:
        spans.append((begins, mark.end, mark))
        begins = mark.end
    if begins < len(text):
        spans.append((begins, len(text), None))
    spans = [span for span in spans if text[span[0] : span[1]].strip(" \t\n.;:,!?")]

    out: list[Clause] = []
    stem: tuple[int, int] | None = None
    inline = False  # whether ``stem`` is an inline list's: its items each open with a marker
    for index, (start, end, edge) in enumerate(spans):
        words = text[start:end]
        following = text[spans[index + 1][0] : spans[index + 1][1]] if index + 1 < len(spans) else ""
        out.append(Clause(start, end, stem))
        if stem is not None:
            # An item ends the list unless the next clause is another item: after a semicolon or a joining comma, or one
            # that opens with a marker. An inline list's items each open with one.
            goes_on = _starts_with_marker(following) or (not inline and edge is not None and edge.kind in ("semicolon", "join"))
            if not goes_on:
                stem = None
            continue
        if edge is not None and edge.kind == "colon":
            lead_in = text[start : edge.start]
            if lead_in.strip() and (_starts_with_marker(following) or _LEAD_IN_END.search(lead_in)):
                begins_at = start + len(lead_in) - len(lead_in.lstrip())
                stem, inline = (begins_at, edge.start), False
            continue
        first = _FIRST_INLINE_MARKER.search(words)
        if first is not None and edge is not None and edge.kind == "semicolon" and _starts_with_marker(following):
            begins_at = start + len(words) - len(words.lstrip())
            stem, inline = (begins_at, start + first.start()), True
    return out


def clause_around(text: str, start: int, end: int) -> Clause:
    """The clause a span of ``text`` stands in: from the last edge before it to the first edge it reaches into or
    includes, with the stem of the clause it begins in. An edge inside the span does not end it (a quote of two clauses
    is read as one), and one the span includes ends it there: until policy-v22 a quote that included its full stop read
    on to the next edge (a fourth external review, 2026-12-06)."""
    found = edges(text)
    first = max((min(edge.end, start) for edge in found if edge.start < start), default=0)
    stop = next((max(edge.start, end) for edge in found if edge.end >= end), len(text))
    stem = next((clause.stem for clause in clauses(text) if clause.start <= start < clause.end), None)
    if stem is not None and stem[0] >= start:
        stem = None  # the span shows its own lead-in
    return Clause(first, stop, stem)


def without_marker(text: str) -> str:
    """``text`` with the list marker it opens with blanked out ("(iii) consequential damages" → "     consequential
    damages"), so that the marker is not read as a word."""
    found = _STARTS_WITH_MARKER.match(text)
    return text if found is None else " " * found.end() + text[found.end() :]


def passage_ends(text: str) -> Sequence[tuple[int, int]]:
    """Where each passage of ``text`` ends, as (the end of its last character, where the next one starts): a sentence's
    stop, a semicolon, or a line break; not a joining comma, or a colon with no line break after it."""
    out: list[tuple[int, int]] = []
    for edge in edges(text):
        written = text[edge.start : edge.end]
        if edge.kind == "join" or (edge.kind == "colon" and "\n" not in written):
            continue
        cut = edge.start + 1 if written[0] in ".;:!?" else edge.start
        resume = edge.end + len(text[edge.end :]) - len(text[edge.end :].lstrip())
        out.append((cut, resume))
    return out
