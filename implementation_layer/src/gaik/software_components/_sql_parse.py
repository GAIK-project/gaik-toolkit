"""Parse SQL with sqlglot and notice a function call that loses one of its arguments.

sqlglot builds many functions from their written arguments by position and ignores
any argument it has no slot for. DuckDB's ``date_trunc('month', ts, 'Europe/Helsinki')``
is read as ``DATE_TRUNC('MONTH', ts)``: the parse succeeds, the render matches the tree,
and the query would run with a different meaning than the one written. ``parse``
marks every such call, and ``dropped_argument`` finds the mark in the finished tree,
so the SQL validators can refuse the query and the agent can write it another way.

An argument can also be lost after the parse: the tree keeps it in a slot that the
render for the dialect leaves out (``string_agg(name, ',', 'x')`` runs as
``LISTAGG(name, ',')``) or reads only as a flag, or a string the tree holds as a bare
word (DuckDB's ``time_bucket`` time zone) comes out as a column name. The render
check in ``dropped_argument`` finds those; see ``_lost_in_render``.

Two checks find the calls the parse loses; both treat an argument as ignored only when
the call comes out the same with a probe value in its place, so a value sqlglot rewrites
on the way in still counts as used: a date part (``'d'`` becomes ``DAY``), a format
string, a JSON path, or a sort order that picks another function.

* **The builder check** wraps the parser's table of function builders. An argument
  the built node holds is used; any other one is replaced with a probe and the call
  built again from copies, so the parsed tree is not touched.
* **The written-call check** reads the calls from the tokens: each name followed by a
  parenthesis, with its top-level arguments split at the commas between them and
  ended by an ``ORDER BY`` directly inside the parenthesis, so the ``'x'`` of
  ``string_agg(name, ',', 'x' ORDER BY name)`` is an argument of its own. An
  argument is used when a node of the parsed tree comes from one of its tokens. Any
  other one is replaced in the call's text with a probe (a string and a column, in
  turn), and the call alone is parsed again; when every probe parses to the same
  node as the call, the argument was ignored. It does not hook into the parser, so
  it covers the functions sqlglot reads with a parser of its own (``QUANTILE``,
  ``CEIL``, DuckDB's ``MAP`` and others, and ``ARG_MAX`` before sqlglot 30.38), which
  the builder table does not reach.

With sqlglot's compiled build (``sqlglot[c]``, the ``sqlglotc`` package) the builder
check cannot run: its parser classes are native, and an instance attribute cannot be
set on them. The written-call check then covers every call, so both builds refuse
the same lossy calls.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Collection, Sequence
from functools import cache
from operator import attrgetter
from typing import Any, NamedTuple

from sqlglot import exp
from sqlglot.dialects.dialect import Dialect
from sqlglot.errors import ErrorLevel
from sqlglot.tokens import TokenType

_DROPPED = "gaik_dropped_argument"

# The calls written in the query, kept on each parsed statement for the render check.
_WRITTEN_CALLS = "gaik_written_calls"

# Two probes, so one of them always differs from the argument it replaces.
_PROBES = (exp.Literal.string("gaik_probe_a"), exp.Literal.string("gaik_probe_b"))

# The render check replaces an argument with each probe of one of these pairs, a
# string and a column: a render can filter or rewrite a string (DuckDB keeps only the
# letters of a regular expression's flags that it knows) but writes a column as it is.
_RENDER_PROBES = (
    (exp.Literal.string("gaik_probe_a"), exp.column("gaik_probe_a")),
    (exp.Literal.string("gaik_probe_b"), exp.column("gaik_probe_b")),
)

# The written-call check replaces an argument with each probe of one of these pairs,
# a string and a column; the second pair stands in where the argument is the first.
_TEXT_PROBES = (("'gaik_probe_a'", "gaik_probe_a"), ("'gaik_probe_b'", "gaik_probe_b"))

_OPENING = frozenset({TokenType.L_PAREN, TokenType.L_BRACKET, TokenType.L_BRACE})
_CLOSING = frozenset({TokenType.R_PAREN, TokenType.R_BRACKET, TokenType.R_BRACE})

# Tokens whose text is quoted: strings of every kind and quoted identifiers.
_QUOTED = frozenset(
    getattr(TokenType, name)
    for name in (
        "STRING",
        "NATIONAL_STRING",
        "RAW_STRING",
        "BIT_STRING",
        "HEX_STRING",
        "BYTE_STRING",
        "HEREDOC_STRING",
        "UNICODE_STRING",
        "IDENTIFIER",
    )
    if hasattr(TokenType, name)
)

# NULL, TRUE and FALSE: sqlglot reads them without a position in the written query.
_KEYWORD_VALUES = (exp.Null, exp.Boolean)

# The render check puts this bare word in place of a bare word the tree holds.
_WORD_PROBE = "GAIK_PROBE_WORD"

# Words that written bare as a call argument do not read as a column in the database,
# though sqlglot reads many as one: each fails there or reads as a value (USER).
# Postgres 18: its reserved and type or function name keywords (kwlist.h). DuckDB 2.0:
# its reserved and type_function keywords (duckdb_keywords()), and the words it reads
# as a value when no column has that name (CURRENT_DATE, USER). A word reserved in one
# database can be a plain column in the other (AT in Postgres, SYSTEM_USER in DuckDB).
# The DuckDB list was checked against duckdb_keywords() and live queries on DuckDB
# 1.1.3, 1.2.2, 1.3.2, 1.4.5, 1.5.6 and 2.0.1.
_RESERVED_WORDS = {
    "postgres": frozenset(
        """
        ALL ANALYSE ANALYZE AND ANY ARRAY AS ASC ASYMMETRIC AUTHORIZATION BINARY BOTH
        CASE CAST CHECK COLLATE COLLATION COLUMN CONCURRENTLY CONSTRAINT CREATE CROSS
        CURRENT_CATALOG CURRENT_DATE CURRENT_ROLE CURRENT_SCHEMA CURRENT_TIME
        CURRENT_TIMESTAMP CURRENT_USER DEFAULT DEFERRABLE DESC DISTINCT DO ELSE END
        EXCEPT FALSE FETCH FOR FOREIGN FREEZE FROM FULL GRANT GROUP HAVING ILIKE IN
        INITIALLY INNER INTERSECT INTO IS ISNULL JOIN LATERAL LEADING LEFT LIKE LIMIT
        LOCALTIME LOCALTIMESTAMP NATURAL NOT NOTNULL NULL OFFSET ON ONLY OR ORDER OUTER
        OVERLAPS PLACING PRIMARY REFERENCES RETURNING RIGHT SELECT SESSION_USER SIMILAR
        SOME SYMMETRIC SYSTEM_USER TABLE TABLESAMPLE THEN TO TRAILING TRUE UNION UNIQUE
        USER USING VARIADIC VERBOSE WHEN WHERE WINDOW WITH
        """.split()
    ),
    "duckdb": frozenset(
        """
        ALL ANALYSE ANALYZE AND ANTI ANY ARRAY AS ASC ASOF ASYMMETRIC AT AUTHORIZATION
        BINARY BOTH BY CASE CAST CHECK COLLATE COLLATION COLUMN CONCURRENTLY CONSTRAINT
        CREATE CROSS CURRENT_CATALOG CURRENT_DATE CURRENT_ROLE CURRENT_SCHEMA
        CURRENT_TIME CURRENT_TIMESTAMP CURRENT_USER DEFAULT DEFERRABLE DESC DESCRIBE
        DISTINCT DO ELSE END EXCEPT FALSE FETCH FOR FOREIGN FREEZE FROM FULL GLOB GROUP
        HAVING ILIKE IN INITIALLY INNER INTERSECT INTO IS ISNULL JOIN LAMBDA LATERAL
        LEADING LEFT LIKE LIMIT LOCALTIME LOCALTIMESTAMP NATURAL NOT NOTNULL NULL OFFSET
        ON ONLY OR ORDER OUTER OVERLAPS PIVOT PIVOT_LONGER PIVOT_WIDER PLACING POSITIONAL
        PRIMARY QUALIFY REFERENCES RETURNING RIGHT SELECT SEMI SESSION_USER SHOW SIMILAR
        SOME SUMMARIZE SYMMETRIC TABLE TABLESAMPLE THEN TO TRAILING TRUE UNION UNIQUE
        UNPACK UNPIVOT USER USING VARIADIC VERBOSE WHEN WHERE WINDOW WITH
        """.split()
    ),
}


class _Call(NamedTuple):
    """A call written in the query, with the arguments no node of the tree comes from."""

    name: str  # in upper case
    start: int  # the first character of the name
    end: int  # the closing parenthesis
    # (first character, last character, the token of a one-token argument or None)
    unheld: list[tuple[int, int, Any]]


class _Source(NamedTuple):
    """A written call as the render check reads it; see ``_keep_written_calls``."""

    start: int
    end: int
    parent: int  # the index of the call around this one, or -1
    quoted: tuple[tuple[Any, str], ...]
    values: frozenset[exp.Expression]


# For a node with a position that no written call is around.
_NO_SOURCE = _Source(-1, -1, -1, (), frozenset())


def parse(sql: str, dialect: str) -> list[exp.Expression | None]:
    """Parse ``sql`` like ``sqlglot.parse(sql, read=dialect)``, marking lossy calls."""
    reader = Dialect.get_or_raise(dialect)
    parser = reader.parser()
    parser_class = type(parser)
    # The written-call check covers the calls the builder check cannot see.
    unchecked: frozenset[str] | None = _parsed_without_builder(parser_class)
    try:
        # An instance attribute, so the dialect's own parser class is left as it is.
        parser.FUNCTIONS = _checked_functions(parser_class)
    except AttributeError:
        unchecked = None  # the compiled build: every call is checked from its text
    tokens = reader.tokenize(sql)
    trees = parser.parse(tokens, sql)
    roots = [tree for tree in trees if tree is not None]
    if roots:
        calls = _written_calls(tokens, parser_class.FUNC_TOKENS, _starts(roots))
        _mark_written_calls(sql, calls, roots, reader, unchecked)
        _keep_written_calls(sql, calls, roots, reader)
    return trees


def dropped_argument(tree: exp.Expression, dialect: str) -> exp.Expression | None:
    """Return the first call in ``tree`` that loses one of its written arguments.

    ``tree`` is a statement from ``parse``. A call loses an argument when the parse
    ignored it, or when the render of ``tree`` for ``dialect`` does (``_lost_in_render``).
    The call is returned with the ``WITHIN GROUP``, ``FILTER`` or ``OVER`` clause
    around it, which can change how it renders.
    """
    marked = next((node for node in tree.walk() if node.meta.get(_DROPPED)), None)
    if marked is not None:
        return _in_context(marked)
    return _lost_in_render(tree, dialect)


# ---------------------------------------------------------------- builder check


@cache
def _checked_functions(parser_class: type) -> dict[str, Callable]:
    return {name: _checked(build) for name, build in parser_class.FUNCTIONS.items()}


def _checked(build: Callable) -> Callable:
    # Passes each call on as sqlglot makes it, and builds the probes the same way.
    # sqlglot's function-call parser gives the arguments only and retries with
    # ``dialect=`` on a TypeError, while from 30.38 its ARG_MAX and MAX_BY parsers
    # give the arguments only, with no retry.
    def checked_build(args: list, *rest: Any, **kwargs: Any) -> exp.Expression:
        node = build(args, *rest, **kwargs)
        if not isinstance(node, exp.Expression):
            return node
        # An argument the node holds, or holds part of, is used. Only the others,
        # rewritten or dropped, need a probe build.
        held = {id(part) for part in node.walk()}
        for index, arg in enumerate(args):
            if not isinstance(arg, exp.Expression):
                continue
            if any(id(part) in held for part in arg.walk()):
                continue
            if _ignores(build, args, index, node, rest, kwargs):
                node.meta[_DROPPED] = True
                break
        return node

    return checked_build


def _ignores(
    build: Callable,
    args: list,
    index: int,
    built: exp.Expression,
    rest: tuple,
    kwargs: dict[str, Any],
) -> bool:
    """Whether the call is built the same when argument ``index`` is another value."""
    probe = _PROBES[1] if args[index] == _PROBES[0] else _PROBES[0]
    trial = [a.copy() if isinstance(a, exp.Expression) else a for a in args]
    trial[index] = probe.copy()
    try:
        other = build(trial, *rest, **kwargs)
    except Exception:
        return False  # the builder reads the argument, so it is not ignored
    return other == built


# ----------------------------------------------------------- written-call check


@cache
def _parsed_without_builder(parser_class: type) -> frozenset[str]:
    """Names sqlglot reads with a parser of its own, which the builder check misses."""
    return frozenset(
        name.upper()
        for name in (*parser_class.FUNCTION_PARSERS, *parser_class.NO_PAREN_FUNCTION_PARSERS)
    )


def _mark_written_calls(
    sql: str,
    calls: list[_Call],
    roots: list[exp.Expression],
    reader: Dialect,
    names: frozenset[str] | None,
) -> None:
    """Mark each call, of ``names`` or of any name, that ignores a written argument."""
    for call in calls:
        if call.unheld and (names is None or call.name in names):
            built = _ignoring_call(sql, call, reader)
            if built is not None:
                _mark(roots, built)


def _starts(roots: list[exp.Expression]) -> list[int]:
    """Where the nodes of the tree come from: the first character of each one's token."""
    return sorted(
        {
            node.meta["start"]
            for root in roots
            for node in root.walk()
            if isinstance(node.meta.get("start"), int)
        }
    )


def _written_calls(
    tokens: Sequence[Any], func_tokens: Collection[Any], starts: list[int]
) -> list[_Call]:
    """The calls written in ``tokens``, each with its top-level arguments that no node
    of the tree comes from (``starts``, see ``_starts``).

    One pass: each opening bracket collects the commas directly inside it, and an
    ``ORDER BY`` directly inside it, which ends its arguments.
    """
    calls = []
    # Per open bracket: its index, then each comma or ORDER BY directly inside it.
    open_brackets: list[list[int]] = []
    for index, token in enumerate(tokens):
        kind = token.token_type
        if kind in _OPENING:
            open_brackets.append([index])
        elif not open_brackets:
            continue
        elif kind in _CLOSING:
            bounds = open_brackets.pop()
            opening, name = bounds[0], bounds[0] - 1
            if (
                tokens[opening].token_type != TokenType.L_PAREN
                or name < 0
                or tokens[name].token_type not in func_tokens
                # A method call or a qualified name; the parse handles it.
                or (name and tokens[name - 1].token_type == TokenType.DOT)
            ):
                continue
            if tokens[bounds[-1]].token_type != TokenType.ORDER_BY:
                bounds.append(index)
            unheld = []
            for before, after in zip(bounds, bounds[1:]):
                first, last = tokens[before + 1], tokens[after - 1]
                if before + 1 < after and not _holds(starts, first.start, last.end):
                    unheld.append((first.start, last.end, first if first is last else None))
            calls.append(_Call(tokens[name].text.upper(), tokens[name].start, token.end, unheld))
        elif tokens[open_brackets[-1][-1]].token_type == TokenType.ORDER_BY:
            continue  # the commas of the ORDER BY list do not split arguments
        elif kind in (TokenType.COMMA, TokenType.ORDER_BY):
            open_brackets[-1].append(index)
    return calls


def _holds(starts: list[int], start: int, end: int) -> bool:
    """Whether a node of the tree comes from a token between ``start`` and ``end``."""
    at = bisect_left(starts, start)
    return at < len(starts) and starts[at] <= end


def _ignoring_call(sql: str, call: _Call, reader: Dialect) -> exp.Expression | None:
    """``call`` as built, if it ignores one of its unheld arguments."""
    start = call.start
    text = sql[start : call.end + 1]
    built = _parse_call(text, reader)
    if built is None:
        return None
    for arg_start, arg_end, _ in call.unheld:
        before, written, after = (
            text[: arg_start - start],
            text[arg_start - start : arg_end - start + 1],
            text[arg_end - start + 1 :],
        )
        probes = _TEXT_PROBES[1] if written in _TEXT_PROBES[0] else _TEXT_PROBES[0]
        if all(_parse_call(before + probe + after, reader) == built for probe in probes):
            return built
    return None


def _parse_call(text: str, reader: Dialect) -> exp.Expression | None:
    """The node ``SELECT <text>`` builds for ``text``, or ``None`` if it does not parse."""
    try:
        statements = reader.parse(f"SELECT {text}")
    except Exception:
        return None
    if len(statements) != 1 or not isinstance(statements[0], exp.Select):
        return None
    selected = statements[0].expressions
    return selected[0] if len(selected) == 1 else None


def _mark(roots: list[exp.Expression], built: exp.Expression) -> None:
    """Mark the node of the tree that is ``built``, or the statement if none is."""
    for root in roots:
        for node in root.walk():
            if node == built:
                node.meta[_DROPPED] = True
                return
    roots[0].meta[_DROPPED] = True


# ----------------------------------------------------------------- render check


def _keep_written_calls(
    sql: str, calls: list[_Call], roots: list[exp.Expression], reader: Dialect
) -> None:
    """Keep, on each statement, every written call with the arguments the tree lost track of.

    An argument no node of the tree comes from is one sqlglot reads without a position
    (``NULL``, ``TRUE``, ``CURRENT_DATE``, ``[]``) or a string or quoted name it
    rewrote. The render check reads, per call: the token type and text of each such
    string or quoted name (``quoted``), and each such argument as sqlglot reads it
    alone (``values``). The calls are sorted by where they start, each with the index
    of the call around it.
    """
    kept: list[_Source] = []
    around: list[int] = []  # the calls around the next one, innermost last
    for call in sorted(calls, key=attrgetter("start")):
        while around and kept[around[-1]].end < call.start:
            around.pop()
        quoted = tuple(
            (token.token_type, token.text)
            for _, _, token in call.unheld
            if token is not None and token.token_type in _QUOTED
        )
        read = (_parse_call(sql[start : end + 1], reader) for start, end, _ in call.unheld)
        values = frozenset(value for value in read if value is not None)
        kept.append(_Source(call.start, call.end, around[-1] if around else -1, quoted, values))
        around.append(len(kept) - 1)
    for root in roots:
        root.meta[_WRITTEN_CALLS] = kept


def _lost_in_render(tree: exp.Expression, dialect: str) -> exp.Expression | None:
    """The first call whose argument the tree keeps but its render for ``dialect`` loses.

    The tree can hold an argument in a slot the dialect's render leaves out, or reads
    only as a flag: ``string_agg(name, ',', 'x')`` is held with ``'x'`` as its
    overflow text, which neither DuckDB's nor Postgres's render writes. Each written
    argument is replaced with a probe value, a string and then a column, on a copy of
    the tree; when the call renders the same with each probe, the argument is lost.
    The call is rendered with the ``WITHIN GROUP``, ``FILTER`` or ``OVER`` clause
    around it, which can change how it renders. An argument is written when a node of
    it comes from the written query, or when it reads the same as an argument of the
    written call that no node comes from (``NULL``, ``CURRENT_DATE``, ``[]``,
    ``NULL::VARCHAR``). When no node of the call has a position, only a ``NULL``,
    ``TRUE`` or ``FALSE`` counts as written. Arguments sqlglot adds itself, such as a
    default it fills in, are not probed.

    A string sqlglot holds as a bare word is lost too when the render writes the word
    as a whole call argument, where the database reads it as a column name: DuckDB's
    ``time_bucket(INTERVAL '1 day', ts, 'Europe/Helsinki')`` would run as
    ``TIME_BUCKET(INTERVAL '1' DAY, ts, EUROPE/HELSINKI)``. So is a quoted name the
    bare word does not read back as (``_reads_as``). A column written bare renders as
    written and passes.
    """
    work = tree.copy()
    written_calls = tree.meta.get(_WRITTEN_CALLS, ())
    for original, call in zip(tree.walk(), work.walk()):
        if not isinstance(call, exp.Func):
            continue
        source = _source_arguments(original, written_calls)
        rewritten = _rewrites_an_argument(original, source)
        context = _in_context(call)
        rendered = _render(context, dialect)
        if rendered is None:
            continue  # the validator's own render refuses the query
        for key, value in list(call.args.items()):
            if isinstance(value, list):
                lost = _lost_items(context, call, key, value, source, rewritten, rendered, dialect)
            elif isinstance(value, exp.Expression):
                lost = _written(value, source, rewritten) and _ignored(
                    context, call, key, None, value, rendered, dialect
                )
                lost = lost or (
                    isinstance(value, exp.Var)
                    and _rewritten_word(value.name, source, dialect)
                    and _stands_alone(
                        _render_with(context, call, key, None, exp.var(_WORD_PROBE), dialect),
                        dialect,
                    )
                )
            else:
                lost = False
            if lost:
                return context
    return None


def _source_arguments(node: exp.Expression, written_calls: Sequence[_Source]) -> _Source | None:
    """The written call ``node`` comes from, as ``_keep_written_calls`` keeps it.

    That call is the innermost one around every token a node of ``node`` comes from.
    ``None`` when no node of ``node`` has a position, as in ``string_agg(NULL, NULL)``.
    """
    starts = [n.meta["start"] for n in node.walk() if isinstance(n.meta.get("start"), int)]
    if not starts:
        return None
    first, last = min(starts), max(starts)
    # The calls nest, sorted by where they start. The last one that starts at or before
    # ``first`` is the call around ``node`` or lies inside that call: follow the calls
    # around it until one ends at or after ``last``.
    at = bisect_right(written_calls, first, key=attrgetter("start")) - 1
    while at >= 0 and written_calls[at].end < last:
        at = written_calls[at].parent
    return written_calls[at] if at >= 0 else _NO_SOURCE


def _rewrites_an_argument(call: exp.Expression, source: _Source | None) -> bool:
    """Whether ``call`` holds one of its written arguments other than it reads alone.

    ``source.values`` holds each written argument that no node comes from, as sqlglot
    reads it alone. One that ``call`` does not hold was rewritten on the way in, as
    ``last_day(ts, 'week')`` holds ``'week'`` as the bare word ``WEEK``; the rewritten
    node has no position, so ``_written`` counts every argument without one as written.
    """
    if source is None or not source.values:
        return False
    held = set(call.walk())
    return any(value not in held for value in source.values)


def _written(arg: exp.Expression, source: _Source | None, rewritten: bool = False) -> bool:
    """Whether ``arg`` is written in the query, not added by sqlglot.

    It is when a node of it has a position, or when it reads the same as an argument
    of its written call that no node has a position for. When no node of the call has
    a position to find that call by, a ``NULL``, ``TRUE`` or ``FALSE`` is written.
    """
    if any(isinstance(node.meta.get("start"), int) for node in arg.walk()):
        return True
    if source is None:
        return type(arg) in _KEYWORD_VALUES
    return rewritten or arg in source.values


def _rewritten_word(word: str, source: _Source | None, dialect: str) -> bool:
    """Whether the bare word ``word`` may stand for a string or a quoted name it changes.

    ``source.quoted`` holds the strings and quoted names of the written call that no
    node comes from. A string written bare reads as a column name; a quoted name
    passes when ``word`` reads back as it (``_reads_as``).
    """
    quoted = source.quoted if source else ()
    if any(kind != TokenType.IDENTIFIER for kind, _ in quoted):
        return True
    return bool(quoted) and not any(_reads_as(word, name, dialect) for _, name in quoted)


def _reads_as(word: str, name: str, dialect: str) -> bool:
    """Whether ``word`` written bare reads as the quoted name ``name`` in ``dialect``.

    Both databases fold only ASCII letters: Postgres folds a bare word to lower case,
    DuckDB compares names without their case. sqlglot writes these words in capitals,
    so ``"start_ts"`` passes in both and ``"Origin"`` in DuckDB only, while
    ``"määrä"``, written ``MÄÄRÄ``, passes in neither. A word the dialect reserves
    (``end``, ``user``) is refused, and so is a word sqlglot does not read back as one
    column (``"origin-offsets"``, a subtraction).
    """
    if word.upper() in _RESERVED_WORDS[dialect]:
        return False
    bare = _parse_call(word, Dialect.get_or_raise(dialect))
    if not (isinstance(bare, exp.Column) and not bare.table and bare.name == word):
        return False
    if dialect == "postgres":
        return word.encode().lower() == name.encode()
    return word.encode().lower() == name.encode().lower()


def _ignored(
    context: exp.Expression,
    call: exp.Expression,
    key: str,
    index: int | None,
    arg: exp.Expression,
    rendered: str,
    dialect: str,
) -> bool:
    """Whether ``context`` renders the same with each probe in place of ``arg``.

    A value (a string, number, word, ``NULL``, ``TRUE`` or ``FALSE``) is replaced with
    a string and then a column. A column or any other expression is replaced with two
    columns: a render can read the text of a string in its place (``sha2(name, bits)``
    renders ``SHA256`` for a column and ``SHAGAIK_PROBE_A`` for a string), so only a
    probe of its own kind shows whether the render uses it.
    """
    if isinstance(arg, exp.Var):
        probes = (exp.var("GAIK_PROBE_A"), exp.var("GAIK_PROBE_B"))
    elif isinstance(arg, (exp.Literal, *_KEYWORD_VALUES)):
        probes = _RENDER_PROBES[1] if arg in _RENDER_PROBES[0] else _RENDER_PROBES[0]
    else:
        probes = tuple(column for _, column in _RENDER_PROBES)
    return all(
        _render_with(context, call, key, index, probe, dialect) == rendered for probe in probes
    )


def _lost_items(
    context: exp.Expression,
    call: exp.Expression,
    key: str,
    items: list,
    source: _Source | None,
    rewritten: bool,
    rendered: str,
    dialect: str,
) -> bool:
    """Whether the render loses a written item of the list argument ``key``.

    Every item is first replaced with a column of its own, in one render: an item whose
    column the render writes is kept. Only the others are probed one by one, so a long
    ``ARRAY[...]`` costs one render, not one per item.
    """
    written = [
        index
        for index, item in enumerate(items)
        if isinstance(item, exp.Expression) and _written(item, source, rewritten)
    ]
    if not written:
        return False
    marked = list(items)
    for index in written:
        marked[index] = exp.column(f"gaik_probe_{index}_x")
    call.set(key, marked)
    try:
        together = (_render(context, dialect) or "").lower()
    finally:
        call.set(key, items)
    return any(
        f"gaik_probe_{index}_x" not in together
        and _ignored(context, call, key, index, items[index], rendered, dialect)
        for index in written
    )


def _render(tree: exp.Expression, dialect: str) -> str | None:
    try:
        return tree.sql(dialect=dialect, unsupported_level=ErrorLevel.IGNORE)
    except Exception:
        return None


def _render_with(
    tree: exp.Expression,
    call: exp.Expression,
    key: str,
    index: int | None,
    probe: exp.Expression,
    dialect: str,
) -> str | None:
    """``tree`` rendered with ``probe`` in place of argument ``key`` (item ``index``)."""
    original = call.args[key]
    if isinstance(original, list):
        trial = list(original)
        trial[index] = probe.copy()
        call.set(key, trial)
    else:
        call.set(key, probe.copy())
    try:
        return _render(tree, dialect)
    finally:
        call.set(key, original)


def _stands_alone(rendered: str | None, dialect: str) -> bool:
    """Whether ``rendered`` writes the word probe bare as a whole call argument."""
    if rendered is None:
        return False
    tokens = Dialect.get_or_raise(dialect).tokenize(rendered)
    for at, token in enumerate(tokens):
        if token.token_type in _QUOTED or token.text.upper() != _WORD_PROBE:
            continue
        before = tokens[at - 1].token_type if at else None
        after = tokens[at + 1].token_type if at + 1 < len(tokens) else None
        if before in (TokenType.L_PAREN, TokenType.COMMA) and after in (
            TokenType.R_PAREN,
            TokenType.COMMA,
        ):
            return True
    return False


def _in_context(call: exp.Expression) -> exp.Expression:
    """The call with the clauses around it that change how it renders.

    Only the call a clause wraps: a function in a window's ``PARTITION BY`` renders
    on its own.
    """
    while call.arg_key == "this" and isinstance(
        call.parent, (exp.WithinGroup, exp.Filter, exp.Window)
    ):
        call = call.parent
    return call
