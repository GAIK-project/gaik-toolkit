"""The text of a plain-text file (.csv, .txt) from its bytes.

A file with a byte order mark is read in the encoding the mark names, UTF-16 without
one by where its NUL bytes fall, and other content as UTF-8. Content that is not UTF-8
is read as Windows-1252 (cp1252), the code page Excel and Notepad save "ANSI" files in
on Western-European Windows, such as a CSV from Excel in a Finnish locale. Content
that is neither, or that holds NUL bytes and is no UTF-8 (binary data), raises
``ValueError`` with the fix in the message.

A file with a UTF-8 byte order mark is UTF-8 whatever follows, and so is one without the
mark whose other non-ASCII characters are mostly valid UTF-8: a byte in it that is no
UTF-8 (a truncated last character, a pasted cp1252 "€") is read as U+FFFD, with a
warning, rather than the whole file as cp1252. With ``strict=True`` it raises instead.
"""

from __future__ import annotations

import codecs
import logging
from pathlib import PurePath

from .._log_names import file_tag
from ..file_type import _utf16_codec

logger = logging.getLogger(__name__)

FALLBACK_ENCODING = "cp1252"


def decode_text(
    data: bytes,
    path: str | PurePath,
    encoding: str | None = None,
    *,
    advice: str = "save it as UTF-8",
    strict: bool = False,
) -> str:
    """Decode a text file's bytes.

    Args:
        data: The file's content.
        path: The file, named in the error message (by its name) and the log.
        encoding: The file's encoding; ``None`` (default) reads it as the module
            docstring says. A UTF-8 byte order mark is dropped in either case.
        advice: What the error message tells the caller to do with content that
            cannot be decoded.
        strict: Raise for UTF-8 with a damaged byte instead of reading that byte as
            U+FFFD, for a caller whose text must be the file's own.

    Raises:
        ValueError: If ``encoding`` is unknown, or the content cannot be decoded
            (with ``strict``, also UTF-8 with a damaged byte).
    """
    name = PurePath(path).name
    if encoding is not None:
        try:
            codec = codecs.lookup(encoding).name
        except LookupError:
            raise ValueError(f"{name}: unknown text encoding {encoding!r}") from None
        if codec == "utf-8":
            codec = "utf-8-sig"
        try:
            return data.decode(codec)
        except UnicodeDecodeError as exc:
            raise ValueError(
                f"{name}: the content is not {encoding} text (byte {exc.start}); "
                "pass the file's own encoding"
            ) from None
    # The UTF-32 little-endian mark starts with the UTF-16 one, so it is checked first.
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        codec = "utf-32"
    elif data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        codec = "utf-16"
    else:
        codec = _utf16_codec(data[:8192]) or "utf-8-sig"
    try:
        return data.decode(codec)
    except UnicodeDecodeError as exc:
        if codec != "utf-8-sig":
            label = "UTF-32" if codec == "utf-32" else "UTF-16"
            raise ValueError(f"{name}: the content is not valid {label} text; {advice}") from None
        first_bad = exc.start
    marked = data.startswith(codecs.BOM_UTF8)
    if marked:
        first_bad += len(codecs.BOM_UTF8)  # utf-8-sig counts from after the mark
    if not marked and b"\x00" in data:
        # Text in an 8-bit code page has no NUL bytes; binary data has them.
        raise ValueError(f"{name}: the content holds NUL bytes, so it is not text; {advice}")
    text = data.decode("utf-8-sig", "replace")
    replaced = text.count("�")
    # Windows-1252 text decoded as UTF-8 gives almost only U+FFFD for its letters; UTF-8
    # with a damaged byte (a truncated last character, a pasted cp1252 "€") gives mostly
    # real ones.
    if marked or sum(ch > "\x7f" for ch in text) - replaced > replaced:
        if strict:
            raise ValueError(
                f"{name}: the content is UTF-8 with a byte that is no UTF-8 "
                f"(byte {first_bad}); {advice}"
            )
        why = "it has a UTF-8 byte order mark" if marked else "it is mostly UTF-8"
        logger.warning(
            "%s: %s; bytes in it that are no UTF-8 are read as U+FFFD", file_tag(path), why
        )
        return text
    try:
        text = data.decode(FALLBACK_ENCODING)
    except UnicodeDecodeError:
        raise ValueError(
            f"{name}: the content is neither UTF-8 nor Windows-1252 text; {advice}"
        ) from None
    logger.warning("%s is not UTF-8; read it as Windows-1252 (cp1252)", file_tag(path))
    return text
