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
  parenthesis, with its top-level arguments split at the commas between them. An
  argument is used when a node of the parsed tree comes from one of its tokens. Any
  other one is replaced in the call's text with a probe (a string and a column, in
  turn), and the call alone is parsed again; when every probe parses to the same
  node as the call, the argument was ignored. It does not hook into the parser, so
  it covers the functions sqlglot reads with a parser of its own (``ARG_MAX``,
  ``QUANTILE``, ``CEIL``, DuckDB's ``MAP`` and others), which the builder table does
  not reach.

With sqlglot's compiled build (``sqlglot[c]``, the ``sqlglotc`` package) the builder
check cannot run: its parser classes are native, and an instance attribute cannot be
set on them. The written-call check then covers every call, so both builds refuse
the same lossy calls.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Callable, Collection, Iterator, Sequence
from functools import cache
from typing import Any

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

# Keyword arguments sqlglot reads without a position in the written query.
_KEYWORDS: dict[Any, type] = {
    TokenType.NULL: exp.Null,
    TokenType.TRUE: exp.Boolean,
    TokenType.FALSE: exp.Boolean,
}

# The render check puts this bare word in place of a bare word the tree holds.
_WORD_PROBE = "GAIK_PROBE_WORD"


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
    _mark_written_calls(sql, tokens, trees, reader, parser_class, unchecked)
    _keep_written_calls(tokens, trees, parser_class)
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
    # ``dialect`` has no default: sqlglot calls a builder with the arguments only and
    # retries with ``dialect=`` on a TypeError, so this always receives it.
    def checked_build(args: list, dialect: Dialect) -> exp.Expression:
        node = _call(build, args, dialect)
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
            if _ignores(build, args, index, node, dialect):
                node.meta[_DROPPED] = True
                break
        return node

    return checked_build


def _call(build: Callable, args: list, dialect: Dialect):
    """Call a builder the way sqlglot's parser does."""
    try:
        return build(args)
    except TypeError:
        return build(args, dialect=dialect)


def _ignores(
    build: Callable, args: list, index: int, built: exp.Expression, dialect: Dialect
) -> bool:
    """Whether the call is built the same when argument ``index`` is another value."""
    probe = _PROBES[1] if args[index] == _PROBES[0] else _PROBES[0]
    trial = [a.copy() if isinstance(a, exp.Expression) else a for a in args]
    trial[index] = probe.copy()
    try:
        other = _call(build, trial, dialect)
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
    tokens: Sequence[Any],
    trees: list[exp.Expression | None],
    reader: Dialect,
    parser_class: type,
    names: frozenset[str] | None,
) -> None:
    """Mark each call, of ``names`` or of any name, that ignores a written argument."""
    roots = [tree for tree in trees if tree is not None]
    if not roots:
        return
    starts = _starts(roots)
    for name, arguments, close in _written_calls(tokens, parser_class.FUNC_TOKENS):
        if names is not None and tokens[name].text.upper() not in names:
            continue
        unheld = [
            (tokens[first].start, tokens[last].end)
            for first, last in arguments
            if not _holds(starts, tokens[first].start, tokens[last].end)
        ]
        if not unheld:
            continue
        built = _ignoring_call(sql, tokens[name].start, tokens[close].end, unheld, reader)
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
    tokens: Sequence[Any], func_tokens: Collection[Any]
) -> Iterator[tuple[int, list[tuple[int, int]], int]]:
    """``(name, [(first, last) token of each top-level argument], closing parenthesis)``.

    One pass: each opening bracket collects the commas directly inside it.
    """
    # (index of the opening bracket, indices of the commas directly inside it)
    open_brackets: list[tuple[int, list[int]]] = []
    for index, token in enumerate(tokens):
        kind = token.token_type
        if kind in _OPENING:
            open_brackets.append((index, []))
        elif kind == TokenType.COMMA and open_brackets:
            open_brackets[-1][1].append(index)
        elif kind in _CLOSING and open_brackets:
            opening, commas = open_brackets.pop()
            name = opening - 1
            if (
                tokens[opening].token_type != TokenType.L_PAREN
                or name < 0
                or tokens[name].token_type not in func_tokens
                # A method call or a qualified name; the parse handles it.
                or (name and tokens[name - 1].token_type == TokenType.DOT)
            ):
                continue
            bounds = [opening, *commas, index]
            arguments = [
                (start + 1, end - 1) for start, end in zip(bounds, bounds[1:]) if start + 1 < end
            ]
            yield name, arguments, index


def _holds(starts: list[int], start: int, end: int) -> bool:
    """Whether a node of the tree comes from a token between ``start`` and ``end``."""
    at = bisect_left(starts, start)
    return at < len(starts) and starts[at] <= end


def _ignoring_call(
    sql: str, start: int, end: int, unheld: list[tuple[int, int]], reader: Dialect
) -> exp.Expression | None:
    """The call at ``sql[start:end + 1]`` as built, if it ignores one of ``unheld``."""
    text = sql[start : end + 1]
    built = _parse_call(text, reader)
    if built is None:
        return None
    for arg_start, arg_end in unheld:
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
    tokens: Sequence[Any], trees: list[exp.Expression | None], parser_class: type
) -> None:
    """Keep, on each statement, every written call with its arguments the tree lost track of.

    An argument of one token that no node of the tree comes from is a string or quoted
    name sqlglot rewrote, or a ``NULL``, ``TRUE`` or ``FALSE``, which sqlglot reads
    without a position. The render check reads these: ``(first character, last
    character, ((token type, text), ...))`` per call.
    """
    roots = [tree for tree in trees if tree is not None]
    if not roots:
        return
    starts = _starts(roots)
    calls = []
    for name, arguments, close in _written_calls(tokens, parser_class.FUNC_TOKENS):
        lost = tuple(
            (tokens[first].token_type, tokens[first].text)
            for first, last in arguments
            if first == last and not _holds(starts, tokens[first].start, tokens[last].end)
        )
        calls.append((tokens[name].start, tokens[close].end, lost))
    for root in roots:
        root.meta[_WRITTEN_CALLS] = calls


def _lost_in_render(tree: exp.Expression, dialect: str) -> exp.Expression | None:
    """The first call whose argument the tree keeps but its render for ``dialect`` loses.

    The tree can hold an argument in a slot the dialect's render leaves out, or reads
    only as a flag: ``string_agg(name, ',', 'x')`` is held with ``'x'`` as its
    overflow text, which neither DuckDB's nor Postgres's render writes. Each written
    argument is replaced with a probe value, a string and then a column, on a copy of
    the tree; when the call renders the same with each probe, the argument is lost.
    The call is rendered with the ``WITHIN GROUP``, ``FILTER`` or ``OVER`` clause
    around it, which can change how it renders. An argument is written when a node of
    it comes from the written query, or when it is a ``NULL``, ``TRUE`` or ``FALSE``
    written as an argument of the call; arguments sqlglot adds itself, such as a
    default it fills in, are not probed.

    A string sqlglot holds as a bare word is lost too when the render writes the word
    as a whole call argument, where the database reads it as a column name: DuckDB's
    ``time_bucket(INTERVAL '1 day', ts, 'Europe/Helsinki')`` would run as
    ``TIME_BUCKET(INTERVAL '1' DAY, ts, EUROPE/HELSINKI)``. So is a quoted Postgres
    name with capitals, which a bare word no longer matches. A column written bare
    renders as written and passes.
    """
    work = tree.copy()
    written_calls = tree.meta.get(_WRITTEN_CALLS, ())
    for original, call in zip(tree.walk(), work.walk()):
        if not isinstance(call, exp.Func):
            continue
        source = _source_arguments(original, written_calls)
        context = _in_context(call)
        rendered = _render(context, dialect)
        if rendered is None:
            continue  # the validator's own render refuses the query
        for key, value in list(call.args.items()):
            if isinstance(value, list):
                lost = _lost_items(context, call, key, value, source, rendered, dialect)
            elif isinstance(value, exp.Expression):
                lost = _written(value, source) and _ignored(
                    context, call, key, None, value, rendered, dialect
                )
                lost = lost or (
                    isinstance(value, exp.Var)
                    and _rewritten_word(source, dialect)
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


def _source_arguments(
    node: exp.Expression, written_calls: Sequence[tuple[int, int, tuple]]
) -> tuple | None:
    """The lost one-token arguments of the written call ``node`` comes from.

    That call is the innermost one around every token a node of ``node`` comes from.
    ``None`` when no node of ``node`` has a position, as in ``string_agg(NULL, NULL)``.
    """
    starts = [n.meta["start"] for n in node.walk() if isinstance(n.meta.get("start"), int)]
    if not starts:
        return None
    first, last = min(starts), max(starts)
    around = [call for call in written_calls if call[0] <= first and last <= call[1]]
    if not around:
        return ()
    return min(around, key=lambda call: call[1] - call[0])[2]


def _written(arg: exp.Expression, source: tuple | None) -> bool:
    """Whether ``arg`` is written in the query, not added by sqlglot.

    A ``NULL``, ``TRUE`` or ``FALSE`` is written when the call has one among its
    written arguments, or when no node of the call has a position to find it by.
    """
    if any(isinstance(node.meta.get("start"), int) for node in arg.walk()):
        return True
    if source is None:
        return type(arg) in _KEYWORDS.values()
    return any(_KEYWORDS.get(kind) is type(arg) for kind, _ in source)


def _rewritten_word(source: tuple | None, dialect: str) -> bool:
    """Whether the call was written with a string, or a quoted name a bare word changes.

    Postgres reads a bare word folded to lower case and some bare words as session
    details (``user``), so every quoted name counts. DuckDB keeps a bare word's
    meaning only for a plain name: ``"origin-offsets"`` comes out as a subtraction.
    """
    return any(
        kind != TokenType.IDENTIFIER or dialect != "duckdb" or not _plain_name(text, dialect)
        for kind, text in source or ()
        if kind in _QUOTED
    )


def _plain_name(text: str, dialect: str) -> bool:
    """Whether ``text`` written bare reads as the one name ``text`` in ``dialect``."""
    try:
        tokens = Dialect.get_or_raise(dialect).tokenize(text)
    except Exception:
        return False
    return (
        len(tokens) == 1
        and tokens[0].token_type == TokenType.VAR
        and tokens[0].text == text
        and text.isascii()
        and text.replace("_", "a").isalnum()
        and not text[0].isdigit()
    )


def _ignored(
    context: exp.Expression,
    call: exp.Expression,
    key: str,
    index: int | None,
    arg: exp.Expression,
    rendered: str,
    dialect: str,
) -> bool:
    """Whether ``context`` renders the same with each probe in place of ``arg``."""
    probes = _RENDER_PROBES[1] if arg in _RENDER_PROBES[0] else _RENDER_PROBES[0]
    return all(
        _render_with(context, call, key, index, probe, dialect) == rendered for probe in probes
    )


def _lost_items(
    context: exp.Expression,
    call: exp.Expression,
    key: str,
    items: list,
    source: tuple,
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
        if isinstance(item, exp.Expression) and _written(item, source)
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
