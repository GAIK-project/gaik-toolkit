"""Take phone numbers and e-mail addresses out of text a user typed, before it is stored or logged.

A comment a user writes about a result is kept where more people read it than
the session itself. What leads straight to a person is replaced by a marker
first; everything else in the text stays as it was typed.

What counts as a phone number is a number of seven digits or more that

- starts with ``+``, with ``0`` or with an area code in brackets
  (``+358 40 123 4567``, ``0401234567``, ``(09) 123 4567``), or
- is written in groups (``555 123 4567``, ``555-123-4567``).

Kept, because a comment about a result is full of them:

- dates, date ranges and times (``1.12.2026``, ``2026-12-01``, ``2025-2026``,
  ``14.30-16.00``);
- a Finnish business ID (``1234567-8``);
- a number written as one run that starts with 1 to 9: an order number, an
  amount (``4500012345``, ``1250000``);
- an amount with thousands separators or decimals (``1 250 000``, ``1234567.89``);
- a number that is part of an identifier (``PO-0045001234``, ``INV2026001``).

This is a filter for what people type by habit, not a guarantee. It misses a
phone number written as one run without ``+`` or ``0`` (``358401234567``) or in
groups of three that read as an amount (``612 345 678``), and an address written
around it ("matti at example dot fi"). It also takes other long grouped numbers
for phone numbers: a card number, an IP address.
"""

from __future__ import annotations

import re

#: What a phone number is replaced by.
PHONE_REMOVED = "[phone number removed]"
#: What an e-mail address is replaced by.
EMAIL_REMOVED = "[email address removed]"

#: The fewest digits a phone number has: shorter numbers are counts, prices and years.
_FEWEST_DIGITS = 7

# The local part is bounded (64 characters is the longest a mail server takes), so a
# long run of letters before an "@" costs a fixed amount per character, not the run's
# length. A longer local part loses its last 64 characters with the address.
_EMAIL = re.compile(r"[\w.+-]{1,64}@[\w-]+(?:\.[\w-]+)+")

_SPACE = r"[    ]"

# Dates, date ranges, times and Finnish business IDs: digits in groups, like a phone
# number, and kept. One capturing group around the whole, for re.split. Not inside a
# longer dotted number (06.12.34.56.78 is a phone number, not the 6th of December).
_KEPT = re.compile(
    rf"""(
        (?<![\w]) (?<!\d\.)
        (?:
            \d{{4}}-\d{{2}}-\d{{2}} (?: [T ] \d{{1,2}} [:.] \d{{2}} (?: [:.] \d{{2}} )? )?
          | \d{{1,2}} \. \d{{1,2}} \. (?: \d{{4}} | \d{{2}} )
          | \d{{1,2}} / \d{{1,2}} / (?: \d{{4}} | \d{{2}} )
          | (?:19|20) \d{{2}} {_SPACE}? [-–] {_SPACE}? (?:19|20) \d{{2}}
          | \d{{1,2}} [.:] \d{{2}} {_SPACE}? [-–] {_SPACE}? \d{{1,2}} [.:] \d{{2}}
          | \d{{7}}-\d
        )
        (?! \w | \.\d )
    )""",
    re.VERBOSE,
)

# A number as people write one: digits, with at most one separator between two of
# them (a space, a hyphen, a dot, a slash, or a bracket with its space). Not part of
# a word, and not the number of an identifier (PO-0045001234, #0045001234,
# .../orders/0045001234).
_NUMBER = re.compile(
    rf"""
    (?<! [\w+#] ) (?<! \w[-_/] )
    [+(]? \d
    (?: (?: {_SPACE} | [-–./] | \) {_SPACE}? | {_SPACE}? \( )? \d )*
    (?! \w )
    """,
    re.VERBOSE,
)

_AREA_CODE = re.compile(r"\(\d{1,5}\)")

# An amount: a decimal number, or a number with thousands separators.
_AMOUNT = re.compile(rf"(?:0|[1-9]\d*)\.\d+|[1-9]\d{{0,2}}(?:(?:{_SPACE}|\.)\d{{3}})+")


def remove_contact_details(text: str) -> str:
    """``text`` with each phone number and e-mail address replaced by a marker.

    ``PHONE_REMOVED`` and ``EMAIL_REMOVED`` are the markers. Nothing else is
    changed, and running it again changes nothing more. The module's docstring
    says what counts as a phone number and what is kept.
    """
    text = _EMAIL.sub(EMAIL_REMOVED, text)
    pieces = _KEPT.split(text)  # the dates are at the odd places, and stay as they are
    pieces[::2] = [_NUMBER.sub(_marker_or_number, piece) for piece in pieces[::2]]
    return "".join(pieces)


def _marker_or_number(match: re.Match[str]) -> str:
    number = match.group()
    opening = ""
    if number[0] == "(" and not _AREA_CODE.match(number):
        # A number in brackets, not an area code: the bracket is the sentence's own.
        opening, number = "(", number[1:]
    return opening + (PHONE_REMOVED if _is_phone_number(number) else number)


def _is_phone_number(number: str) -> bool:
    if sum(character.isdigit() for character in number) < _FEWEST_DIGITS:
        return False
    if _AMOUNT.fullmatch(number):
        return False
    if number[0] in "+(0":
        return True
    # In groups: a phone number. One run of digits: an order number or an amount.
    return not number.isdigit()
