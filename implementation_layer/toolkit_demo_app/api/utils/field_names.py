"""Give generated field names back the letters of the language they were written in.

A field name in a schema is an ASCII key: gaik writes ``päivämäärä`` as ``paivamaara``
and ``Größe`` as ``grosse`` (``gaik.software_components.extractor.field_key``). Releases
before that key function turned every character outside a-z and 0-9 into an underscore,
so ``päivämäärä`` arrived as ``p_iv_m_r``. Here the names are matched against the words
of the prompt and of the field descriptions, and the original spelling is put back in
what the user sees: the schema listing, the extracted data and the report.
"""

import re
import unicodedata
from typing import Any, get_args

from pydantic import BaseModel

try:
    from gaik.software_components.extractor import field_key as _gaik_field_key
except ImportError:  # a gaik release without field_key
    _gaik_field_key = None
# A private helper: without it the keys still come from field_key, and a restored
# label keeps a camelCase word whole.
try:
    from gaik.software_components.extractor.schema import _split_camel_case
except ImportError:
    _split_camel_case = None

MAX_PHRASE_WORDS = 8
_SPLIT = re.compile(r"[.\n:;,()!?/|•]+")
_WORD = re.compile(r"\w+")


def _generator_name(text: str) -> str:
    """What a gaik release without ``field_key`` makes of a phrase."""
    return re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_").lower()


def field_key(name: str) -> str:
    """The key the installed gaik gives a field name in a schema and in the data."""
    return _gaik_field_key(name) if _gaik_field_key else _generator_name(name)


def _ascii_name(text: str) -> str:
    """The phrase with accents removed: ``päivämäärä`` -> ``paivamaara``."""
    plain = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch))
    return _generator_name(plain)


def _snake(words: list[str]) -> str:
    return "_".join(word.lower() for word in words)


def restore_field_names(names: set[str], texts: list[str]) -> dict[str, str]:
    """Map generated names to their original spelling, when a phrase in *texts* gives it.

    A name is restored from a phrase when gaik, or a gaik release before ``field_key``,
    would have produced exactly that name from the phrase, or when the name is the
    phrase without its accents.
    """
    wanted = {name for name in names if name}
    found: dict[str, str] = {}
    for text in texts:
        for segment in _SPLIT.split(text or ""):
            words = _WORD.findall(segment)
            for start in range(len(words)):
                for size in range(1, MAX_PHRASE_WORDS + 1):
                    phrase = words[start : start + size]
                    if len(phrase) < size:
                        break
                    restored = _snake(phrase)
                    if restored.isascii():
                        continue
                    # The key comes from the phrase as written, so "tarkastusPäivä"
                    # gives "tarkastus_paiva". A schema saved by an older gaik keeps
                    # its older names, tried only when the key is not a field of its
                    # own: "Größe" is "grosse", not also a field "gr_e".
                    key = field_key("_".join(phrase))
                    if key in wanted:
                        keys: tuple[str, ...] = (key,)
                        if _split_camel_case:
                            # The label keeps the word break the key has, so
                            # "tarkastusPäivä" and "tarkastuspäivä" stay two names.
                            restored = _snake([_split_camel_case(word) for word in phrase])
                    else:
                        keys = (_generator_name(restored), _ascii_name(restored))
                    for key in keys:
                        if key in wanted and key not in found:
                            found[key] = restored
    return found


def _child_models(annotation: Any) -> list[type[BaseModel]]:
    found = []
    for arg in get_args(annotation):
        if isinstance(arg, type) and issubclass(arg, BaseModel):
            found.append(arg)
        else:
            found.extend(_child_models(arg))
    return found


def schema_names_and_descriptions(schema: type[BaseModel]) -> tuple[set[str], list[str]]:
    """Every field name of the schema, with those of nested records, and the descriptions."""
    names: set[str] = set()
    descriptions: list[str] = []
    for name, info in schema.model_fields.items():
        names.add(name)
        if info.description:
            descriptions.append(info.description)
        for child in _child_models(info.annotation):
            child_names, child_descriptions = schema_names_and_descriptions(child)
            names |= child_names
            descriptions += child_descriptions
    return names, descriptions


def field_name_mapping(schema: type[BaseModel], user_requirements: str) -> dict[str, str]:
    names, descriptions = schema_names_and_descriptions(schema)
    return restore_field_names(names, [user_requirements, *descriptions])


def rename_keys(data: Any, mapping: dict[str, str]) -> Any:
    """The data with its keys renamed, at every depth. A rename never overwrites a key."""
    if not mapping:
        return data
    if isinstance(data, list):
        return [rename_keys(item, mapping) for item in data]
    if isinstance(data, dict):
        renamed: dict[Any, Any] = {}
        for key, value in data.items():
            target = mapping.get(key, key) if isinstance(key, str) else key
            if target != key and (target in data or target in renamed):
                target = key
            renamed[target] = rename_keys(value, mapping)
        return renamed
    return data


def rename_described_fields(fields: list[dict], mapping: dict[str, str]) -> list[dict]:
    """The schema listing (name, type, description, children) with restored names."""
    if not mapping:
        return fields
    return [
        {
            **field,
            "name": mapping.get(field["name"], field["name"]),
            **(
                {"children": rename_described_fields(field["children"], mapping)}
                if field.get("children")
                else {}
            ),
        }
        for field in fields
    ]
