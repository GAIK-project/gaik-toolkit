"""Take phone numbers and e-mail addresses out of text a user typed, before it is stored or logged.

A comment a user writes about a result is kept where more people read it than
the session itself. What leads straight to a person is replaced by a marker
first; everything else in the text stays as it was typed.

A phone number is a number of seven digits or more that starts with ``+`` or
with ``0``, written as one run or in groups: ``0401234567``, ``040 123 4567``,
``(09) 123 4567``, ``+358 40 123 4567``, ``+358 (0)40 123 4567``,
``(+358) 40 123 4567``, ``00358 40 123 4567``. That is how a number is written in Finland and how a
foreign number is written from Finland.

Every other number is kept, because a comment about a result is full of them:
order numbers, amounts, ranges, counts, references. So are the numbers that
start with ``0`` and are not phone numbers: dates and times (``01.12.2026``,
``08.00-16.00``), a Finnish business ID (``0123456-7``), a decimal (``0.25``),
and the number of an identifier (``PO-0045001234``, ``#0045001234``).

This is a filter for what people type by habit, not a guarantee. It misses

- a phone number written without ``+`` or ``0``, as some countries write theirs
  (``555 123 4567``, ``358401234567``);
- a phone number with a letter right after it (``0401234567e``), and a landline
  number glued to a word with a hyphen or a slash (``puh/091234567``; a mobile
  number written so is removed);
- an address written around it ("matti at example dot fi").

A number with two or more digits written right after a phone number of fewer
than nine digits, a space apart, is removed with it. A number that starts with
``0`` and is none of the kept kinds is taken for a phone number
(``0045001234``), and so is the rest of an amount whose middle group starts
with ``0`` when another number follows it (``1 050 000 12``).
"""

from __future__ import annotations

import re

#: What a phone number is replaced by.
PHONE_REMOVED = "[phone number removed]"
#: What an e-mail address is replaced by.
EMAIL_REMOVED = "[email address removed]"

#: The fewest digits a phone number has: shorter numbers are counts, codes and years.
_FEWEST_DIGITS = 7
#: With this many digits a number is whole, and what follows it is another number:
#: 09 123 4567 and 040 123 4567 written from Finland, +358 9 123 4567 from abroad.
_WHOLE_NATIONAL = 9
_WHOLE_INTERNATIONAL = 11

# The local part is bounded (64 characters is the longest a mail server takes), so a
# long run of letters before an "@" costs a fixed amount per character, not the run's
# length. A longer local part loses its last 64 characters with the address.
# The last part of the domain is letters: next@15.0.3 is a package, not an address.
_EMAIL = re.compile(r"[\w.+-]{1,64}@[\w-]+(?:\.[\w-]+)*\.[^\W\d_]{2,}(?![\d_])")

_SPACE = r"[ \u00a0\u2009\u202f]"

# What is kept although it may start with 0 and has digits in groups, tried before a
# phone number at each place: dates and times, a Finnish business ID, an amount. Not
# inside a longer dotted number (06.12.34.56.78 is a phone number, not a date).
_KEPT = rf"""
    (?<! [\w+] ) (?<! \d[.,] )
    (?:
        \d{{4}}-\d{{2}}-\d{{2}} (?: [T ] \d{{1,2}} [:.] \d{{2}} (?: [:.] \d{{2}} )? )?
      | \d{{1,2}} \. \d{{1,2}} \. (?: (?:19|20) \d{{2}} | \d{{2}} )
      | \d{{1,2}} / \d{{1,2}} / (?: (?:19|20) \d{{2}} | \d{{2}} )
      | \d{{1,2}} - \d{{1,2}} - (?:19|20) \d{{2}}
      | (?:19|20) \d{{2}} / \d{{1,2}} / \d{{1,2}}
      | (?:19|20) \d{{2}} {_SPACE}? [-–] {_SPACE}? (?:19|20) \d{{2}}
      | \d{{1,2}} [.:] \d{{2}} {_SPACE}? [-–] {_SPACE}? \d{{1,2}} [.:] \d{{2}}
      | \d{{7}}-\d
      | [1-9] \d{{0,2}} (?: (?: {_SPACE} | \. ) \d{{3}} )+ (?! {_SPACE} \d ) (?: [.,] \d+ )?
      | (?: 0 | [1-9] \d* ) [.,] \d+
    )
    (?! \w | [.,]\d )
"""

# The next place to look at: something kept, or where a phone number may start.
_NEXT = re.compile(
    rf"(?P<kept> {_KEPT} ) | (?P<start> \+ (?=\d) | \( (?=0\d|\+\d) | 0 )", re.VERBOSE
)

# A phone number's first digits; then its groups, each a separator and digits. Not
# 000: no number starts so, and an amount's own groups do (1 000 000 12 kpl).
_HEAD = re.compile(r"\+\d+|\(\+\d+\)|\(0\d{1,4}\)|0(?!00)\d*")
_GROUP = re.compile(rf"(?:{_SPACE}{{1,2}}|[-–./])(\d+)")
# Right after a country code: an area code or the national 0 in brackets
# (+358 (0)40 ..., +1 (555) ...).
_AFTER_CODE = re.compile(rf"{_SPACE}?\((\d{{1,5}})\)")
# Right after brackets the digits may follow with no separator: (09)1234567.
_AFTER_BRACKETS = re.compile(rf"(?:{_SPACE}{{1,2}}|[-–./])?(\d+)")
# A Finnish mobile number, digits only.
_MOBILE = re.compile(r"0(?:4\d|50)\d{6,8}")


def remove_contact_details(text: str) -> str:
    """``text`` with each phone number and e-mail address replaced by a marker.

    ``PHONE_REMOVED`` and ``EMAIL_REMOVED`` are the markers. Nothing else is
    changed, and running it again changes nothing more. The module's docstring
    says what counts as a phone number, what is kept and what is missed.
    """
    text = _EMAIL.sub(EMAIL_REMOVED, text)
    cleaned: list[str] = []
    done = 0  # how far the text has been copied or replaced
    removed_to = -1  # where the phone number removed last ended
    while (found := _NEXT.search(text, done)) is not None:
        start = found.start()
        if found.lastgroup == "kept":
            end = found.end()
        else:
            end = start
            before = _standing_before(text, start, after_marker=start == removed_to)
            if before != "word":
                end = _phone_number_end(text, start)
                if before == "glue" and not _is_mobile_number(text[start:end]):
                    end = start
        if found.lastgroup == "start" and end > start:
            cleaned += [text[done:start], PHONE_REMOVED]
            removed_to = end
        else:
            end = max(end, start + 1)
            cleaned.append(text[done:end])
        done = end
    cleaned.append(text[done:])
    return "".join(cleaned)


def _standing_before(text: str, start: int, *, after_marker: bool) -> str:
    """What stands right before a number that starts at ``start``.

    ``"word"``: the number is inside a word or a number, or is an identifier's own
    (#0045001234), and is no phone number. ``"glue"``: it is glued to a word with a
    hyphen or a slash, where an identifier's number stands (PO-0045001234,
    .../orders/0045001234). ``""``: nothing that says anything.
    """
    before = "" if start == 0 or after_marker else text[start - 1]
    if text[start] == "+":
        return "word" if before == "+" else ""
    if before.isalnum() or before in ("_", "+", "#"):
        return "word"
    if before in ("-", "_", "/") and start >= 2 and _is_word(text[start - 2]):
        return "glue"
    return ""


def _is_mobile_number(number: str) -> bool:
    """A Finnish mobile number: the one number taken out of an identifier's place
    (gsm-0401234567, Matti/0401234567)."""
    return _MOBILE.fullmatch("".join(filter(str.isdigit, number))) is not None


def _phone_number_end(text: str, start: int) -> int:
    """Where the phone number that starts at ``start`` ends; ``start`` when none does."""
    head = _HEAD.match(text, start)
    if head is None:
        return start
    end = head.end()
    digits = _digits(head.group())
    international = head.group().startswith(("+", "(+", "00"))
    whole = _WHOLE_NATIONAL
    if international:
        whole = _WHOLE_INTERNATIONAL + (2 if text[start] == "0" else 0)  # 00 is not the number's
    after_brackets = text[start] == "("
    if international and (code := _AFTER_CODE.match(text, end)) is not None:
        end, digits, after_brackets = code.end(), digits + len(code.group(1)), True
    # After a country code the area code may be one digit (+358 9 ...). Anywhere else a
    # single digit a space apart is not the number's: "040 123 4567 3 times".
    one_digit_group = international
    while digits < whole:
        group = (_AFTER_BRACKETS if after_brackets else _GROUP).match(text, end)
        if group is None or (len(group.group(1)) < 2 and not one_digit_group):
            break
        end, digits = group.end(), digits + len(group.group(1))
        after_brackets = one_digit_group = False
    if digits < _FEWEST_DIGITS:
        return start
    if end < len(text) and _is_word(text[end]):
        return start  # runs on into a word: a code, not a number someone answers
    return end


def _digits(text: str) -> int:
    return sum(character.isdigit() for character in text)


def _is_word(character: str) -> bool:
    return character.isalnum() or character == "_"
