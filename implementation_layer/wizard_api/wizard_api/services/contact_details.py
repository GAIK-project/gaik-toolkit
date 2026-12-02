"""Take e-mail addresses out of text a user typed, before it is stored or logged.

A comment a user writes about a result is kept where more people read it than
the session itself. What leads straight to a person is replaced by a marker
first; everything else in the text stays as it was typed.

This is a filter for what people type by habit, not a guarantee: an address
written around it ("matti at example dot fi") stays.
"""

from __future__ import annotations

import re

#: What an e-mail address is replaced by.
EMAIL_REMOVED = "[email address removed]"

# The local part is bounded (64 characters is the longest a mail server takes), so a
# long run of letters before an "@" costs a fixed amount per character, not the run's
# length. A longer local part loses its last 64 characters with the address.
_EMAIL = re.compile(r"[\w.+-]{1,64}@[\w-]+(?:\.[\w-]+)+")


def remove_contact_details(text: str) -> str:
    """``text`` with each e-mail address replaced by ``EMAIL_REMOVED``.

    Nothing else is changed. Running it again changes nothing more.
    """
    return _EMAIL.sub(EMAIL_REMOVED, text)
