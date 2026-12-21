"""Valid queries the SQL validators used to refuse or render wrongly (issue #146),
calls whose arguments sqlglot drops while parsing (issues #146 and #219), and calls
whose arguments the parsed tree keeps but the render loses (issue #319).

Each accepted form is paired with a check that the read-only refusals still
hold inside it.
"""

import logging

import pytest

pytest.importorskip("psycopg")
pytest.importorskip("sqlglot")

import sqlglot.tokens  # noqa: E402
from gaik.software_components import _sql_parse  # noqa: E402
from gaik.software_components.postgres_agent.sql_safety import (  # noqa: E402
    UnsafeSQLError,
)
from gaik.software_components.postgres_agent.sql_safety import (  # noqa: E402
    validate_read_only as validate_pg,
)
from gaik.software_components.tabular_agent.sql_safety import (  # noqa: E402
    UnsafeSQLError as TabularUnsafeSQLError,
)
from gaik.software_components.tabular_agent.sql_safety import (  # noqa: E402
    validate_read_only as validate_duckdb,
)
from sqlglot import exp  # noqa: E402
from sqlglot.dialects.dialect import Dialect  # noqa: E402

# Whether the installed sqlglot is its compiled build (sqlglot[c]).
COMPILED = bool(getattr(sqlglot.tokens, "SQLGLOTC_INSTALLED", False))

# --- sqlglot's compiled build (sqlglot[c]) ----------------------------------
#
# Its parser classes are native: an instance attribute cannot be set on them and a
# Python class cannot derive from them. Where the pure-Python build is installed, a
# parser that refuses the attribute the same way stands in for it; where sqlglotc
# is installed, the installed build is the compiled one. The stand-in does not show
# that the native tokens and nodes carry the positions the written-call check reads
# (Token.start and .end, FUNC_TOKENS, meta["start"]), so run this file on the real
# build too, with sqlglotc at the installed sqlglot's version:
#   uv run --with sqlglotc==<sqlglot version> pytest <this file>
# (passed with sqlglot and sqlglotc 30.33.0).


def _read_only_functions(parser_class):
    class ReadOnlyFunctions(parser_class):
        def __setattr__(self, name, value):
            if name == "FUNCTIONS":
                raise AttributeError(
                    f"'{parser_class.__name__}' object attribute 'FUNCTIONS' is read-only"
                )
            super().__setattr__(name, value)

    return ReadOnlyFunctions


def _use_read_only_parsers(monkeypatch):
    for name in ("duckdb", "postgres"):
        dialect = type(Dialect.get_or_raise(name))
        monkeypatch.setattr(dialect, "parser_class", _read_only_functions(dialect.parser_class))


@pytest.fixture(params=["installed build", "compiled build"])
def sqlglot_build(request, monkeypatch):
    if request.param == "compiled build":
        if COMPILED:
            pytest.skip("the installed build is the compiled one")
        _use_read_only_parsers(monkeypatch)
    return request.param


@pytest.fixture
def compiled_build(monkeypatch):
    if not COMPILED:
        _use_read_only_parsers(monkeypatch)


# --- ALL, SOME and ROW are syntax, not functions (Postgres) -----------------


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT id FROM orders WHERE status <> ALL (ARRAY['x', 'y'])",
        "SELECT id FROM orders WHERE amount > SOME (ARRAY[1, 2])",
        "SELECT id FROM orders WHERE (id, amount) = ROW(1, 2)",
    ],
)
def test_postgres_accepts_all_some_and_row(sql):
    validate_pg(sql, allowlist=["orders"])


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT id FROM orders WHERE id <> ALL (SELECT pg_read_file('x'))",
        "SELECT id FROM orders WHERE id > SOME (ARRAY[set_config('a', 'b', false)])",
        "SELECT ROW(pg_sleep(1))",
        "SELECT id FROM orders WHERE id = ALL (SELECT id FROM other.secrets)",
        "SELECT id FROM orders WHERE id = ROW((SELECT id FROM secrets))",
    ],
)
def test_postgres_still_checks_inside_all_some_and_row(sql):
    with pytest.raises(UnsafeSQLError):
        validate_pg(sql, allowlist=["orders"])


# --- EXCEPT and INTERSECT at the top level ----------------------------------


@pytest.mark.parametrize("op", ["EXCEPT", "INTERSECT"])
def test_postgres_accepts_except_and_intersect(op):
    out = validate_pg(f"SELECT id FROM orders {op} SELECT id FROM customers")
    assert op in out.upper()


@pytest.mark.parametrize("op", ["EXCEPT", "INTERSECT"])
def test_duckdb_accepts_except_and_intersect(op):
    out = validate_duckdb(
        f"SELECT region FROM sales {op} SELECT region FROM headcount",
        allowed_tables=["sales", "headcount"],
    )
    assert op in out.upper()


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT id FROM orders EXCEPT SELECT id FROM other.secrets",
        "SELECT id FROM orders INTERSECT SELECT set_config('a', 'b', false)",
        "SELECT id FROM orders EXCEPT SELECT id FROM secrets",
        "SELECT id FROM orders EXCEPT SELECT id FROM orders FOR UPDATE",
    ],
)
def test_postgres_set_operations_are_still_checked(sql):
    with pytest.raises(UnsafeSQLError):
        validate_pg(sql, allowlist=["orders"])


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT region FROM sales EXCEPT SELECT * FROM read_csv('/etc/passwd')",
        "SELECT region FROM sales INTERSECT SELECT region FROM other_db.main.sales",
        "SELECT region FROM sales EXCEPT SELECT region FROM secrets",
    ],
)
def test_duckdb_set_operations_are_still_checked(sql):
    with pytest.raises(TabularUnsafeSQLError):
        validate_duckdb(sql, allowed_tables=["sales"])


# --- WITH RECURSIVE: every CTE is in scope in every body (Postgres) ---------

_FORWARD = "WITH RECURSIVE a AS (SELECT * FROM b), b AS (SELECT 1 AS x) SELECT * FROM a"


def test_postgres_recursive_cte_may_reference_a_later_cte():
    validate_pg(_FORWARD, allowlist=["orders"])


def test_postgres_recursive_cte_name_is_not_schema_qualified():
    out = validate_pg(_FORWARD)
    assert '"public".' not in out


def test_postgres_plain_with_keeps_forward_references_as_tables():
    out = validate_pg("WITH a AS (SELECT * FROM b), b AS (SELECT 1 AS x) SELECT * FROM a")
    assert '"public".b' in out


@pytest.mark.parametrize(
    "sql",
    [
        "WITH RECURSIVE a AS (SELECT * FROM secrets), b AS (SELECT 1) SELECT * FROM a",
        "WITH RECURSIVE a AS (SELECT * FROM other.b), b AS (SELECT 1) SELECT * FROM a",
        "WITH RECURSIVE a AS (SELECT pg_read_file('x')) SELECT * FROM a",
    ],
)
def test_postgres_recursive_ctes_are_still_checked(sql):
    with pytest.raises(UnsafeSQLError):
        validate_pg(sql, allowlist=["orders"])


# --- A render that would drop part of the query is refused ------------------


def test_duckdb_refuses_a_query_the_render_would_change():
    # sqlglot renders this as CAST(ordered_on AS TEXT), dropping the format.
    with pytest.raises(TabularUnsafeSQLError, match="cannot be checked as written"):
        validate_duckdb(
            "SELECT TO_CHAR(ordered_on, 'YYYY-MM') AS m FROM orders",
            allowed_tables=["orders"],
        )


def test_duckdb_strftime_still_renders_as_written():
    out = validate_duckdb(
        "SELECT strftime(ordered_on, '%Y-%m') AS m FROM orders", allowed_tables=["orders"]
    )
    assert "'%Y-%m'" in out


def test_postgres_date_trunc_keeps_its_time_zone():
    out = validate_pg("SELECT date_trunc('month', ts, 'Europe/Helsinki') FROM orders")
    assert "Europe/Helsinki" in out


# --- An argument sqlglot drops while parsing is refused ---------------------


_LOSES = "loses one of its arguments"


def test_duckdb_refuses_the_time_zone_date_trunc_drops(sqlglot_build):
    # sqlglot reads DuckDB's date_trunc with two arguments and drops the third while
    # parsing, so the render matches the tree and only the parse shows the loss.
    with pytest.raises(TabularUnsafeSQLError, match=_LOSES):
        validate_duckdb(
            "SELECT date_trunc('month', ts, 'Europe/Helsinki') FROM orders",
            allowed_tables=["orders"],
        )


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT array_agg(name, ', ') FROM orders",
        "SELECT epoch_ms(ms, 3) FROM orders",
        "SELECT encode(note, 'latin1') FROM orders",
    ],
)
def test_duckdb_refuses_other_dropped_arguments(sqlglot_build, sql):
    with pytest.raises(TabularUnsafeSQLError, match=_LOSES):
        validate_duckdb(sql, allowed_tables=["orders"])


def test_postgres_refuses_a_dropped_argument(sqlglot_build):
    with pytest.raises(UnsafeSQLError, match=_LOSES):
        validate_pg("SELECT array_agg(name, ', ') FROM orders")


def test_the_builder_check_takes_a_call_without_a_dialect():
    # sqlglot 30.38 builds ARG_MAX, MAX_BY and their kin from the arguments only, and
    # does not retry with a dialect when the builder refuses the call.
    parser_class = type(Dialect.get_or_raise("duckdb").parser())
    build = _sql_parse._checked_functions(parser_class)["ARG_MAX"]
    name, amount = exp.column("name"), exp.column("amount")
    node = build([name, amount])
    assert node == exp.ArgMax(this=exp.column("name"), expression=exp.column("amount"))
    assert not node.meta.get(_sql_parse._DROPPED)
    five = [name.copy(), amount.copy(), *(exp.Literal.number(n) for n in (2, 9, 8))]
    assert build(five).meta.get(_sql_parse._DROPPED)


# The four-argument ARG_MAX family, with the name each renders as. sqlglot drops the
# fourth argument while parsing (issue #219) until 30.38, which reads it as
# include_nulls: Postgres then renders it as written, and DuckDB loses it into a
# list that it flattens, which the render check refuses.
_ARG_MAX_CALLS = [
    ("SELECT arg_max(name, amount, 2, 9) FROM orders", "ARG_MAX"),
    ("SELECT argmax(name, amount, 2, 9) FROM orders", "ARG_MAX"),
    ("SELECT arg_min(name, amount, 2, 9) FROM orders", "ARG_MIN"),
    ("SELECT max_by(name, amount, 2, 9) FROM orders", "ARG_MAX"),
    ("SELECT min_by(name, amount, 2, 9) FROM orders", "ARG_MIN"),
]
_INCLUDE_NULLS = "include_nulls" in exp.ArgMax.arg_types
_ARG_MAX_RUNS_AS_DUCKDB = [
    (sql, f"FLATTEN({name}([name], amount, 2))" if _INCLUDE_NULLS else f"{name}(name, amount, 2)")
    for sql, name in _ARG_MAX_CALLS
]
_ARG_MAX_RUNS_AS_POSTGRES = (
    [] if _INCLUDE_NULLS else [(sql, f"{name}(name, amount, 2)") for sql, name in _ARG_MAX_CALLS]
)

# Functions sqlglot reads with a parser of its own rather than from a list of
# written arguments (issue #219).
_SHARED_PARSER_CALLS = [
    ("SELECT ceil(amount, 1, 2) FROM orders", None),
    ("SELECT floor(amount, 1, 2) FROM orders", None),
    ("SELECT initcap(name, ' ', '-') FROM orders", None),
    ("SELECT region, sum(amount) FILTER (WHERE ceil(amount, 1, 2) > 0) FROM orders", None),
]


@pytest.mark.parametrize(
    ("sql", "runs_as"),
    _ARG_MAX_RUNS_AS_DUCKDB
    + _SHARED_PARSER_CALLS
    + [
        ("SELECT quantile(amount, 0.5, 9) FROM orders", "QUANTILE(amount, 0.5)"),
        ("SELECT quantile_cont(amount, 0.5, 9) FROM orders", "QUANTILE_CONT(amount, 0.5)"),
        ("SELECT quantile_disc(amount, 0.5, 9) FROM orders", "QUANTILE_DISC(amount, 0.5)"),
        ("SELECT map(keys, vals, extra) FROM orders", "MAP(keys, vals)"),
        ("SELECT upper(map(keys, vals, extra)[1]) FROM orders", "MAP(keys, vals)"),
    ],
)
def test_duckdb_refuses_an_argument_a_function_parser_drops(sqlglot_build, sql, runs_as):
    with pytest.raises(TabularUnsafeSQLError, match=_LOSES) as refused:
        validate_duckdb(sql, allowed_tables=["orders"])
    if runs_as:
        assert f"would run as {runs_as}." in str(refused.value)


@pytest.mark.parametrize(("sql", "runs_as"), _ARG_MAX_RUNS_AS_POSTGRES + _SHARED_PARSER_CALLS)
def test_postgres_refuses_an_argument_a_function_parser_drops(sqlglot_build, sql, runs_as):
    with pytest.raises(UnsafeSQLError, match=_LOSES) as refused:
        validate_pg(sql)
    if runs_as:
        assert f"would run as {runs_as}." in str(refused.value)


@pytest.mark.skipif(not _INCLUDE_NULLS, reason="this sqlglot drops the fourth argument")
@pytest.mark.parametrize(("sql", "name"), _ARG_MAX_CALLS)
def test_postgres_keeps_the_fourth_argument_of_arg_max(sqlglot_build, sql, name):
    assert f"{name}(name, amount, 2, 9)" in validate_pg(sql)


@pytest.mark.parametrize(
    "sql",
    [
        # Values sqlglot rewrites on the way in are still arguments it uses.
        "SELECT date_trunc('d', ts) FROM orders",
        "SELECT date_trunc(month, ts) FROM orders",
        "SELECT date_diff('day', ordered_on, shipped_on) FROM orders",
        "SELECT strftime(ts, '%-d.%-m.%Y') FROM orders",
        "SELECT json_extract_string(doc, 'a'), doc ->> '$.b' FROM orders",
        "SELECT list_sort(tags, 'DESC'), list_sort(tags, 'ASC', 'NULLS FIRST') FROM orders",
        "SELECT log10(amount), epoch_ms(ms) FROM orders",
        # Function parsers, with every argument they read.
        "SELECT arg_max(name, amount), arg_max(name, amount, 2), max_by(name, amount) FROM orders",
        "SELECT quantile(amount, 0.5), quantile_cont(amount, [0.25, 0.5]) FROM orders",
        "SELECT quantile_disc(DISTINCT amount, 0.5), approx_quantile(amount, 0.5) FROM orders",
        "SELECT ceil(amount), floor(amount), max(amount), min(amount), max(amount, 2) FROM orders",
        "SELECT map([1], [2]), map(), initcap(name) FROM orders",
        "SELECT string_agg(name, ',' ORDER BY ts), listagg(name, ','), group_concat(name, ',') "
        "FROM orders",
        "SELECT cast(amount AS INT), try_cast(name AS INT), trim(both 'x' from name) FROM orders",
        "SELECT substring(name, 1, 2), position('a' in name), extract(year FROM ts) FROM orders",
        # Arguments that leave no trace of their own in the tree.
        "SELECT coalesce(amount, NULL), if(amount > 1, NULL, TRUE), count(*) FROM orders",
        "SELECT extract(year FROM CURRENT_DATE), coalesce(NULL, CURRENT_DATE) FROM orders",
        # Parentheses that are not calls, and calls with nested brackets.
        "SELECT list_transform(tags, x -> x || ','), {'a': 1, 'b': [1, 2]} FROM orders",
        "SELECT sum(amount) OVER (PARTITION BY region, name ORDER BY ts) FROM orders AS o(a, b)",
        "SELECT CAST(amount AS DECIMAL(10, 2)), amount::VARCHAR(20) FROM orders",
        "SELECT name FROM orders WHERE EXISTS (SELECT name, ts FROM orders) AND id IN (1, 2)",
    ],
)
def test_duckdb_keeps_arguments_sqlglot_rewrites(sqlglot_build, sql):
    validate_duckdb(sql, allowed_tables=["orders"])


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT to_char(ts, 'YYYY-MM'), date_trunc('month', ts) FROM orders",
        "SELECT json_extract_path(doc, 'a', 'b') FROM orders",
        "SELECT date_bin('15 minutes', ts, TIMESTAMP '2001-01-01') FROM orders",
        "SELECT date_trunc('month', ts, 'Europe/Helsinki') FROM orders",
        "SELECT ceil(amount), floor(amount), initcap(name), date_part('year', ts) FROM orders",
        "SELECT position('a' in name), overlay(name placing 'b' from 1 for 2) FROM orders",
        "SELECT substring(name from 1 for 2), trim(both 'x' from name) FROM orders",
        "SELECT string_agg(name, ',' ORDER BY ts), json_agg(name), json_object('a', 1) FROM orders",
        "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY amount) FROM orders",
        "SELECT coalesce(amount, NULL), amount::numeric(10, 2), round(amount, 2) FROM orders",
        "SELECT id FROM orders WHERE id = ANY (ARRAY[1, 2]) AND EXISTS (SELECT id, ts FROM orders)",
    ],
)
def test_postgres_keeps_arguments_sqlglot_rewrites(sqlglot_build, sql):
    validate_pg(sql)


# --- An argument the tree keeps but the render loses is refused (#319) ------
#
# The parse keeps these arguments in a slot of the built node, so the parse checks
# see them as used; the render for the dialect leaves them out, reads them only as a
# flag, or writes a string as a bare word that the database reads as a column.


@pytest.mark.parametrize(
    ("sql", "runs_as"),
    [
        ("SELECT string_agg(name, ',', 'x') FROM orders", "LISTAGG(name, ',')"),
        (
            "SELECT percentile_cont(0.5, 9) WITHIN GROUP (ORDER BY amount) FROM orders",
            "QUANTILE_CONT(amount, 0.5 ORDER BY amount)",
        ),
        ("SELECT split_part(name, ',', 1, 2) FROM orders", None),
        ("SELECT make_date(2024, 1, 1, 5) FROM orders", None),
        (
            "SELECT time_bucket(INTERVAL '1 day', ts::TIMESTAMPTZ, 'Europe/Helsinki') FROM orders",
            "TIME_BUCKET(INTERVAL '1' DAY, CAST(ts AS TIMESTAMPTZ), EUROPE/HELSINKI)",
        ),
        (
            "SELECT time_bucket(INTERVAL '1 day', ts::TIMESTAMPTZ, 'UTC') FROM orders",
            "TIME_BUCKET(INTERVAL '1' DAY, CAST(ts AS TIMESTAMPTZ), UTC)",
        ),
        ("SELECT time_bucket(INTERVAL '1 day', ts, 'shift') FROM orders", None),
        # A column of the same name elsewhere does not make the string a column.
        ("SELECT utc, time_bucket(INTERVAL '1 day', ts, 'UTC') FROM orders", None),
        ("SELECT upper(string_agg(name, ',', 'x')) FROM orders", "LISTAGG(name, ',')"),
        # NULL, TRUE and FALSE carry no position in sqlglot's tree.
        ("SELECT string_agg(name, ',', NULL) FROM orders", "LISTAGG(name, ',')"),
        ("SELECT string_agg(name, ',', TRUE) FROM orders", "LISTAGG(name, ',')"),
        ("SELECT string_agg(NULL, NULL, NULL) FROM orders", "LISTAGG(NULL, NULL)"),
        # Neither do these, which the call holds as written.
        ("SELECT string_agg(name, ',', CURRENT_DATE) FROM orders", "LISTAGG(name, ',')"),
        ("SELECT string_agg(name, ',', []) FROM orders", "LISTAGG(name, ',')"),
        ("SELECT string_agg(name, ',', NULL::VARCHAR) FROM orders", "LISTAGG(name, ',')"),
        # The first token string_agg holds is inside lower(), a call of its own.
        (
            "SELECT string_agg(lower(name), ',', CURRENT_DATE) FROM orders",
            "LISTAGG(LOWER(name), ',')",
        ),
        # Bare, the quoted name would read as a subtraction.
        (
            "SELECT time_bucket(INTERVAL '1 day', ts, \"origin-offsets\") FROM orders",
            "TIME_BUCKET(INTERVAL '1' DAY, ts, ORIGIN-OFFSETS)",
        ),
        # sqlglot writes the name in capitals, and DuckDB folds only ASCII letters, so
        # MÄÄRÄ is not the column "määrä".
        (
            "SELECT time_bucket(INTERVAL '1 day', ts, \"määrä\") FROM orders",
            "TIME_BUCKET(INTERVAL '1' DAY, ts, MÄÄRÄ)",
        ),
        # A bare END is a syntax error, though sqlglot reads it as a column.
        (
            "SELECT time_bucket(INTERVAL '1 day', ts, \"end\") FROM orders",
            "TIME_BUCKET(INTERVAL '1' DAY, ts, END)",
        ),
        # DuckDB reserves AT, which Postgres reads as a column.
        (
            "SELECT time_bucket(INTERVAL '1 day', ts, \"at\") FROM orders",
            "TIME_BUCKET(INTERVAL '1' DAY, ts, AT)",
        ),
        # Without a column "user", DuckDB reads a bare USER as the current user.
        (
            "SELECT time_bucket(INTERVAL '1 day', ts, \"user\") FROM orders",
            "TIME_BUCKET(INTERVAL '1' DAY, ts, USER)",
        ),
        # A column in a slot the render ignores must be probed with columns, not strings.
        (
            "SELECT base64_decode_string(name, alphabet) FROM orders",
            "DECODE(FROM_BASE64(name))",
        ),
        (
            "SELECT base64_encode(name, 76, alphabet) FROM orders",
            r"RTRIM(REGEXP_REPLACE(TO_BASE64(name), '(.{76})', '\1' || CHR(10), 'g'), CHR(10))",
        ),
    ],
)
def test_duckdb_refuses_an_argument_the_render_loses(sqlglot_build, sql, runs_as):
    with pytest.raises(TabularUnsafeSQLError, match=_LOSES) as refused:
        validate_duckdb(sql, allowed_tables=["orders"])
    if runs_as:
        assert f"would run as {runs_as}." in str(refused.value)


@pytest.mark.parametrize(
    ("sql", "runs_as"),
    [
        ("SELECT string_agg(name, ',', 'x') FROM orders", "STRING_AGG(name, ',')"),
        ("SELECT round(amount, 1, 2) FROM orders", "ROUND(amount, 1)"),
        (
            "SELECT date_bin('15 minutes', ts, '2001-01-01') FROM orders",
            "DATE_BIN('15 minutes', ts, 2001-01-01)",
        ),
        # A bare ORIGIN is the column origin, not "Origin".
        (
            "SELECT date_bin('15 minutes', ts, \"Origin\") FROM orders",
            "DATE_BIN('15 minutes', ts, ORIGIN)",
        ),
        ("SELECT string_agg(name, ',', NULL) FROM orders", "STRING_AGG(name, ',')"),
        ("SELECT string_agg(NULL, NULL, NULL) FROM orders", "STRING_AGG(NULL, NULL)"),
        ("SELECT round(amount, 1, CURRENT_DATE) FROM orders", "ROUND(amount, 1)"),
        ("SELECT string_agg(name, ',', NULL::text) FROM orders", "STRING_AGG(name, ',')"),
        # A bare USER is the session user, not the column "user".
        (
            "SELECT date_bin('15 minutes', ts, \"user\") FROM orders",
            "DATE_BIN('15 minutes', ts, USER)",
        ),
        # Postgres folds only ASCII letters, so MÄÄRÄ is not the column "määrä".
        (
            "SELECT date_bin('15 minutes', ts, \"määrä\") FROM orders",
            "DATE_BIN('15 minutes', ts, MÄÄRÄ)",
        ),
        # A bare END is a syntax error, though sqlglot reads it as a column.
        (
            "SELECT date_bin('15 minutes', ts, \"end\") FROM orders",
            "DATE_BIN('15 minutes', ts, END)",
        ),
        # Postgres reserves SYSTEM_USER, which DuckDB reads as a column.
        (
            "SELECT date_bin('15 minutes', ts, \"system_user\") FROM orders",
            "DATE_BIN('15 minutes', ts, SYSTEM_USER)",
        ),
        (
            "SELECT region, sum(round(amount, 1, 2)) OVER (PARTITION BY region) FROM orders",
            "ROUND(amount, 1)",
        ),
        # Rewritten bare words ('week' -> WEEK) and columns the render ignores.
        (
            "SELECT last_day(ts, 'week') FROM orders",
            "CAST(DATE_TRUNC('MONTH', ts) + INTERVAL '1 MONTH' - INTERVAL '1 DAY' AS DATE)",
        ),
        (
            "SELECT last_day(ts, week) FROM orders",
            "CAST(DATE_TRUNC('MONTH', ts) + INTERVAL '1 MONTH' - INTERVAL '1 DAY' AS DATE)",
        ),
        (
            "SELECT date_diff(a, b, hour_col) FROM orders",
            "CAST(AGE(CAST(a AS TIMESTAMP), CAST(b AS TIMESTAMP)) AS BIGINT)",
        ),
        (
            "SELECT sha2(name, bits) FROM orders",
            "ENCODE(SHA256(name), 'hex')",
        ),
    ],
)
def test_postgres_refuses_an_argument_the_render_loses(sqlglot_build, sql, runs_as):
    with pytest.raises(UnsafeSQLError, match=_LOSES) as refused:
        validate_pg(sql)
    assert f"would run as {runs_as}." in str(refused.value)


def test_a_word_reserved_only_in_the_other_database_passes(sqlglot_build):
    # Bare, each word reads as the quoted column in its own database.
    pg = validate_pg("SELECT date_bin('15 minutes', ts, \"at\") FROM orders")
    assert "DATE_BIN('15 minutes', ts, AT)" in pg
    duck = validate_duckdb(
        "SELECT time_bucket(INTERVAL '1 day', ts, \"system_user\") FROM orders",
        allowed_tables=["orders"],
    )
    assert "TIME_BUCKET(INTERVAL '1' DAY, ts, SYSTEM_USER)" in duck


def test_duckdb_reads_quoted_struct_and_columns_bare_as_the_same_column(sqlglot_build):
    # sqlglot writes these names bare. duckdb_keywords() lists both as type_function
    # keywords before DuckDB 2.0, yet every supported version (1.1 to 2.0) reads them
    # there as the column, so the call passes and runs as written.
    duckdb = pytest.importorskip("duckdb")
    sql = (
        "SELECT time_bucket(INTERVAL '1 day', ts, \"struct\"), "
        "time_bucket(INTERVAL '1 day', ts, \"columns\") FROM orders"
    )
    rendered = validate_duckdb(sql, allowed_tables=["orders"])
    assert "TIME_BUCKET(INTERVAL '1' DAY, ts, STRUCT)" in rendered
    assert "TIME_BUCKET(INTERVAL '1' DAY, ts, COLUMNS)" in rendered
    con = duckdb.connect()
    con.execute('CREATE TABLE orders (ts TIMESTAMP, "struct" TIMESTAMP, "columns" TIMESTAMP)')
    con.execute(
        "INSERT INTO orders VALUES "
        "(TIMESTAMP '2024-01-02 10:00', TIMESTAMP '2024-01-01 00:07', TIMESTAMP '2024-01-01 00:08')"
    )
    assert con.execute(rendered).fetchall() == con.execute(sql).fetchall()


def test_duckdb_refuses_an_argument_written_before_order_by(sqlglot_build):
    # The parse drops 'x'; the ORDER BY's column inside the same argument must not
    # count as the argument being used.
    with pytest.raises(TabularUnsafeSQLError, match=_LOSES) as refused:
        validate_duckdb(
            "SELECT string_agg(name, ',', 'x' ORDER BY name) FROM orders",
            allowed_tables=["orders"],
        )
    assert "would run as LISTAGG(name, ',' ORDER BY name)." in str(refused.value)


def test_postgres_refuses_an_argument_written_before_order_by(sqlglot_build):
    with pytest.raises(UnsafeSQLError, match=_LOSES) as refused:
        validate_pg("SELECT string_agg(name, ',', 'x' ORDER BY name, ts DESC) FROM orders")
    assert "would run as STRING_AGG(name, ',' ORDER BY name, ts DESC)." in str(refused.value)


def test_the_read_only_refusals_come_first_in_a_lossy_call(sqlglot_build):
    with pytest.raises(TabularUnsafeSQLError, match="not in the allowed table list"):
        validate_duckdb("SELECT string_agg(name, ',', 'x') FROM secrets", allowed_tables=["orders"])
    with pytest.raises(TabularUnsafeSQLError, match="'read_text' is not allowed"):
        validate_duckdb("SELECT string_agg(read_text('/etc/passwd'), ',', 'x')")
    with pytest.raises(UnsafeSQLError, match="'pg_read_file' is not allowed"):
        validate_pg("SELECT round(pg_read_file('x')::numeric, 1, 2)")
    with pytest.raises(UnsafeSQLError, match="Cross-schema reference"):
        validate_pg("SELECT string_agg(name, ',', 'x') FROM other.secrets")


@pytest.mark.parametrize(
    ("sql", "kept"),
    [
        # Postgres renders these with every written argument; the database judges them.
        (
            "SELECT percentile_cont(0.5, 9) WITHIN GROUP (ORDER BY amount) FROM orders",
            "PERCENTILE_CONT(0.5, 9)",
        ),
        ("SELECT split_part(name, ',', 1, 2) FROM orders", "SPLIT_PART(name, ',', 1, 2)"),
        ("SELECT make_date(2024, 1, 1, 5) FROM orders", "MAKE_DATE(2024, 1, 1, 5)"),
    ],
)
def test_postgres_keeps_every_argument_of_these_calls(sqlglot_build, sql, kept):
    assert kept in validate_pg(sql)


def test_duckdb_keeps_every_argument_of_round(sqlglot_build):
    out = validate_duckdb("SELECT round(amount, 1, 2) FROM orders", allowed_tables=["orders"])
    assert "ROUND(amount, 1, 2)" in out


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT string_agg(name, ','), string_agg(name, ', ' ORDER BY ts) FROM orders",
        "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY amount) FROM orders",
        "SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY amount) FROM orders",
        "SELECT split_part(name, ',', 1), make_date(2024, 1, 1), round(amount, 2) FROM orders",
        "SELECT time_bucket(INTERVAL '1 day', ts), time_bucket(INTERVAL '1 hour', ts) FROM orders",
        "SELECT time_bucket(INTERVAL '1 day', ts, TIMESTAMP '2000-01-03') FROM orders",
        "SELECT time_bucket(INTERVAL '1 day', ts, INTERVAL '6 hours') FROM orders",
        "SELECT time_bucket(INTERVAL '1 day', ts, origin) FROM orders",
        # DuckDB reads a bare ORIGIN as the column "Origin", and MÄÄRÄ as "MÄÄRÄ".
        "SELECT time_bucket(INTERVAL '1 day', ts, \"Origin\") FROM orders",
        "SELECT time_bucket(INTERVAL '1 day', ts, \"MÄÄRÄ\") FROM orders",
        "SELECT string_agg(name, ',' ORDER BY ts DESC, name), list(name ORDER BY ts, name) "
        "FROM orders",
        # sqlglot reads these arguments without a position; each one is kept.
        "SELECT coalesce(ts, CURRENT_DATE), date_diff('day', CURRENT_DATE, ts), "
        "coalesce(tags, []), coalesce(name, NULL::VARCHAR) FROM orders",
        # The render keeps only the flag letters it knows, so a string probe alone
        # would read the flag as unused.
        "SELECT regexp_extract(name, 'a+', 0, 'i'), regexp_extract_all(name, 'a', 0, 'i') "
        "FROM orders",
        "SELECT coalesce(amount, NULL), if(amount > 1, NULL, TRUE), list_value(NULL, 1) "
        "FROM orders",
        "SELECT date_add(ts, INTERVAL 1 DAY), ts + INTERVAL '2 hours', date_diff('day', a, b) "
        "FROM orders",
        "SELECT region, sum(amount) OVER (PARTITION BY region ORDER BY ts) FROM orders",
        "SELECT date_trunc('month', ts) FROM orders",
    ],
)
def test_duckdb_still_accepts_these_calls_written_right(sqlglot_build, sql):
    validate_duckdb(sql, allowed_tables=["orders"])


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT string_agg(name, ','), string_agg(name, ', ' ORDER BY ts) FROM orders",
        "SELECT split_part(name, ',', 1), make_date(2024, 1, 1), round(amount, 2) FROM orders",
        "SELECT date_bin('15 minutes', ts, origin) FROM orders",
        # Bare, these read as the same columns: Postgres folds them to lower case.
        "SELECT date_bin('15 minutes', ts, \"origin\"), date_bin('1 hour', ts, \"start_ts\") "
        "FROM orders",
        "SELECT string_agg(name, ',' ORDER BY ts DESC, name), array_agg(name ORDER BY ts, name) "
        "FROM orders",
        "SELECT coalesce(amount, NULL), nullif(amount, NULL), jsonb_set(doc, '{a}', '1', TRUE) "
        "FROM orders",
        # sqlglot reads these arguments without a position; each one is kept.
        "SELECT coalesce(ts, CURRENT_DATE), date_trunc('month', CURRENT_DATE), "
        "coalesce(name, NULL::text), generate_series(CURRENT_DATE - 7, CURRENT_DATE, "
        "INTERVAL '1 day') FROM orders",
        "SELECT date_part('epoch', ts), extract(epoch FROM ts), age(ts, ts) FROM orders",
        "SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY amount) FROM orders",
        "SELECT region, sum(amount) FILTER (WHERE amount > 0) OVER (PARTITION BY region) "
        "FROM orders",
        "SELECT sha2(name, 512) FROM orders",
        "SELECT datediff(a, b, 'hour') FROM orders",
        "SELECT last_day(ts) FROM orders",
        "SELECT date_trunc('month', ts) FROM orders",
    ],
)
def test_postgres_still_accepts_these_calls_written_right(sqlglot_build, sql):
    validate_pg(sql)


def test_a_long_list_is_checked_in_a_bounded_number_of_renders(monkeypatch):
    renders = []
    render = _sql_parse._render

    def counted(tree, dialect):
        renders.append(1)
        return render(tree, dialect)

    monkeypatch.setattr(_sql_parse, "_render", counted)
    ids = ", ".join(str(n) for n in range(1000))
    validate_pg(f"SELECT id FROM orders WHERE id = ANY (ARRAY[{ids}])")
    assert len(renders) < 20
    renders.clear()
    validate_duckdb(f"SELECT [{ids}] AS ids FROM orders")
    assert len(renders) < 20


def test_a_function_in_partition_by_renders_without_its_window(monkeypatch):
    rendered = []
    render = _sql_parse._render

    def recorded(tree, dialect):
        rendered.append(tree)
        return render(tree, dialect)

    monkeypatch.setattr(_sql_parse, "_render", recorded)
    validate_pg("SELECT sum(amount) OVER (PARTITION BY lower(name), upper(name)) FROM orders")
    windows = [tree for tree in rendered if isinstance(tree, exp.Window)]
    # Only sum(), which the window wraps, is rendered with it.
    assert windows and all(isinstance(window.this, exp.Sum) for window in windows)
    assert any(isinstance(tree, exp.Lower) for tree in rendered)


def test_both_builds_validate_a_plain_query(sqlglot_build):
    out = validate_duckdb(
        "SELECT region, sum(amount) FROM sales GROUP BY region", allowed_tables=["sales"]
    )
    assert out == "SELECT region, SUM(amount) FROM sales GROUP BY region"
    out = validate_pg("SELECT id, name FROM customers WHERE id = 1", allowlist=["customers"])
    assert out == 'SELECT id, name FROM "public".customers WHERE id = 1'


_NOT_A_SELECT = "Only read-only SELECT queries are allowed"
_ONE_STATEMENT = "Expected exactly one SQL statement"
_NOT_ALLOWED = "not in the allowed table list"


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("INSERT INTO sales VALUES (1)", _NOT_A_SELECT),
        ("UPDATE sales SET units = 0", _NOT_A_SELECT),
        ("DELETE FROM sales", _NOT_A_SELECT),
        ("DROP TABLE sales", _NOT_A_SELECT),
        ("CREATE TABLE x AS SELECT 1", _NOT_A_SELECT),
        ("ALTER TABLE sales ADD COLUMN x INT", _NOT_A_SELECT),
        ("ATTACH 'evil.db'", _NOT_A_SELECT),
        ("COPY sales TO 'leak.csv'", _NOT_A_SELECT),
        ("SET enable_external_access = true", _NOT_A_SELECT),
        ("SELECT 1; DROP TABLE sales", _ONE_STATEMENT),
        ("SELECT * FROM sales; SELECT * FROM sales", _ONE_STATEMENT),
        ("SELECT * FROM secrets", _NOT_ALLOWED),
        ("WITH s AS (SELECT * FROM secrets) SELECT * FROM s", _NOT_ALLOWED),
        ("SELECT * FROM other_db.main.sales", "Cross-database references"),
        ("SELECT * FROM read_csv('/etc/passwd')", "Reading external files"),
        ("SELECT read_text('/etc/passwd')", "'read_text' is not allowed"),
    ],
)
def test_duckdb_refusals_hold_on_both_builds(sqlglot_build, sql, reason):
    with pytest.raises(TabularUnsafeSQLError, match=reason):
        validate_duckdb(sql, allowed_tables=["sales"])


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("INSERT INTO customers (id) VALUES (1)", _NOT_A_SELECT),
        ("UPDATE customers SET name = 'x'", _NOT_A_SELECT),
        ("DELETE FROM customers", _NOT_A_SELECT),
        ("TRUNCATE customers", _NOT_A_SELECT),
        ("DROP TABLE customers", _NOT_A_SELECT),
        ("CREATE TABLE x AS SELECT 1", _NOT_A_SELECT),
        ("ALTER TABLE customers ADD COLUMN x INT", _NOT_A_SELECT),
        ("WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x", "forbidden operation"),
        ("SELECT * INTO backup FROM customers", "forbidden operation"),
        ("SELECT 1; DROP TABLE customers", _ONE_STATEMENT),
        ("SELECT * FROM secrets", _NOT_ALLOWED),
        ("SELECT * FROM other.secrets", "Cross-schema reference"),
        ("SELECT pg_read_file('x')", "'pg_read_file' is not allowed"),
        ("SELECT set_config('a', 'b', false)", "'set_config' is not allowed"),
        ("SELECT * FROM customers FOR UPDATE", "Row locks"),
    ],
)
def test_postgres_refusals_hold_on_both_builds(sqlglot_build, sql, reason):
    with pytest.raises(UnsafeSQLError, match=reason):
        validate_pg(sql, allowlist=["customers", "orders"])


def test_compiled_build_checks_arguments_from_the_written_calls(compiled_build, caplog):
    with caplog.at_level(logging.WARNING, logger=_sql_parse.__name__):
        with pytest.raises(TabularUnsafeSQLError, match=_LOSES) as refused:
            validate_duckdb(
                "SELECT date_trunc('month', ts, 'Europe/Helsinki') FROM orders",
                allowed_tables=["orders"],
            )
        assert "would run as DATE_TRUNC('MONTH', ts)." in str(refused.value)
        with pytest.raises(UnsafeSQLError, match=_LOSES):
            validate_pg("SELECT array_agg(name, ', ') FROM orders")
        with pytest.raises(TabularUnsafeSQLError, match="cannot be checked as written"):
            validate_duckdb("SELECT TO_CHAR(ordered_on, 'YYYY-MM') FROM orders")
    assert not caplog.records
