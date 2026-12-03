"""The text of a plain-text file (.csv, .txt) from its bytes.

A file with a byte order mark is read in the encoding the mark names, UTF-16 without
one by where its NUL bytes fall, and other content as UTF-8. Content that is not UTF-8
is read as Windows-1252 (cp1252), the code page Excel and Notepad save "ANSI" files in
on Western-European Windows, such as a CSV from Excel in a Finnish locale. Content
that is neither, or that holds NUL bytes and is no UTF-8 (binary data), raises
``ValueError`` with the fix in the message.

A file with a UTF-8 byte order mark is UTF-8 whatever follows, and so is one without the
mark whose other non-ASCII characters are mostly valid UTF-8 (three for each damaged
byte, or more valid than damaged when the content is no cp1252 only because of bytes
inside valid UTF-8 characters): a byte in it that is no UTF-8 (a truncated last
character, a pasted cp1252 "€") is read as U+FFFD, with a warning, rather than the whole
file as cp1252. With ``strict=True`` it raises instead.
"""

from __future__ import annotations

import codecs
import logging
from pathlib import PurePath

from .._log_names import file_tag
from ..file_type import _utf16_codec

logger = logging.getLogger(__name__)

FALLBACK_ENCODING = "cp1252"
# The bytes cp1252 has no character for, as UTF-8 with "surrogateescape" reads them
# when they are not inside a UTF-8 character.
_UNDEFINED_ESCAPED = tuple(chr(0xDC00 + byte) for byte in (0x81, 0x8D, 0x8F, 0x90, 0x9D))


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
    # The UTF-32 little-endian mark starts with the UTF-16 one, so it is checked first; a
    # UTF-8 mark is taken at its word before the guess at UTF-16 without a mark.
    marked = data.startswith(codecs.BOM_UTF8)
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        codec = "utf-32"
    elif data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        codec = "utf-16"
    else:
        codec = ("utf-8-sig" if marked else None) or _utf16_codec(data[:8192]) or "utf-8-sig"
    try:
        return data.decode(codec)
    except UnicodeDecodeError as exc:
        if codec != "utf-8-sig":
            label = "UTF-32" if codec == "utf-32" else "UTF-16"
            raise ValueError(f"{name}: the content is not valid {label} text; {advice}") from None
        # utf-8-sig counts from after the mark.
        first_bad = exc.start + (len(codecs.BOM_UTF8) if marked else 0)
    if not marked and b"\x00" in data:
        # Text in an 8-bit code page has no NUL bytes; binary data has them.
        raise ValueError(f"{name}: the content holds NUL bytes, so it is not text; {advice}")
    if not marked:
        real, replaced = _utf8_counts(data)
        # UTF-8 with a damaged byte gives at least three real characters for each U+FFFD;
        # with fewer, the content is read as Windows-1252 when it is that.
        if real < 3 * replaced:
            try:
                text = data.decode(FALLBACK_ENCODING)
            except UnicodeDecodeError:
                # Windows-1252 leaves five bytes undefined and a UTF-8 letter such as "ā"
                # (C4 81) holds one, so content that is no Windows-1252 either stays UTF-8
                # while its real characters outnumber the U+FFFD and each of those bytes
                # is inside one: one on its own is another code page's letter.
                if real <= replaced or not _undefined_in_fallback_are_utf8(data):
                    raise ValueError(
                        f"{name}: the content is neither UTF-8 nor Windows-1252 text; {advice}"
                    ) from None
            else:
                logger.warning("%s is not UTF-8; read it as Windows-1252 (cp1252)", file_tag(path))
                return text
    if strict:
        raise ValueError(
            f"{name}: the content is UTF-8 with a byte that is no UTF-8 "
            f"(byte {first_bad}); {advice}"
        )
    why = "it has a UTF-8 byte order mark" if marked else "it is mostly UTF-8"
    logger.warning("%s: %s; bytes in it that are no UTF-8 are read as U+FFFD", file_tag(path), why)
    return data.decode("utf-8-sig", "replace")


def _undefined_in_fallback_are_utf8(data: bytes) -> bool:
    """Whether every byte cp1252 has no character for is inside an intact UTF-8 character.

    Decoded in 1 MiB steps, as in ``_utf8_counts``.
    """
    decoder = codecs.getincrementaldecoder("utf-8")("surrogateescape")
    step = 1 << 20
    view = memoryview(data)
    for start in range(0, len(data), step):
        chunk = decoder.decode(view[start : start + step], final=start + step >= len(data))
        if any(escaped in chunk for escaped in _UNDEFINED_ESCAPED):
            return False
    return True


def _utf8_counts(data: bytes) -> tuple[int, int]:
    """The real non-ASCII characters and the U+FFFD in content read as UTF-8.

    Windows-1252 text read as UTF-8 gives U+FFFD for almost every letter: its lowercase
    letters are followed by ASCII, which no UTF-8 sequence is. Only an uppercase accented
    letter followed by a symbol ("É™", "Ä”") happens to be a valid pair. UTF-8 with a
    damaged byte (a truncated last character, a "€" pasted from a cp1252 file) gives
    mostly real characters.

    The content is decoded in 1 MiB steps, so a large Windows-1252 file is not held
    twice.
    """
    decoder = codecs.getincrementaldecoder("utf-8-sig")("replace")
    real = replaced = 0
    step = 1 << 20
    view = memoryview(data)
    for start in range(0, len(data), step):
        chunk = decoder.decode(view[start : start + step], final=start + step >= len(data))
        bad = chunk.count("\ufffd")
        replaced += bad
        real += len(chunk) - len(chunk.encode("ascii", "ignore")) - bad
    return real, replaced
