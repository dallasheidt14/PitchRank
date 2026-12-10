"""Pin the Reddit Pulse history table, its narrow role, and the guards migration that follows it.

tests/integration/test_reddit_pulse_guards_sql.py executes both migrations when CI's PostgreSQL
service is there; these text assertions pin each statement's shape without one. They cover
the shapes whose loss is silent: a browser-role grant on the table (pg_default_acl hands
anon DML on every new public relation here), the role gaining UPDATE/DELETE or a wider
SELECT set, a CHECK or the current-week trigger loosening, and a later migration changing
any of them. The guards file is the one later migration allowed to touch the table.

Every assertion runs on comment-stripped SQL scoped to one statement. Not detected: a
grant issued from dynamic SQL (`EXECUTE format(...)`).
"""

import re
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"
THIS = "20261210120000_reddit_pulse_weeks.sql"
GUARDS = "20261210130000_reddit_pulse_weeks_guards.sql"
TRIGGER_FN = "reddit_pulse_weeks_current_week_only"

TABLE = "reddit_pulse_weeks"
ROLE = "reddit_pulse"

EXPECTED_SELECTS = {"games", "teams", "rankings_full", "team_merge_map", TABLE}
EXPECTED_COLUMNS = {
    "week": "text primary key",
    "run_at": "timestamptz not null default now()",
    "status": "text not null check (status in ('complete','incomplete'))",
    "total_calls": "int not null",
    "failed_calls": "int not null",
    "spend_usd": "numeric(8,5) not null",
    "monid_balance_usd": "numeric(8,4)",
    "topics": "jsonb not null default '[]'",
}


def _executable(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"--[^\n]*", "", text)


def _migrations() -> list[Path]:
    return sorted(MIGRATIONS.glob("*.sql"))


def _statements(sql: str) -> list[str]:
    """Top-level statements; a DO $$ ... $$ block is kept whole."""
    out, buf, in_dollar = [], [], False
    for line in _executable(sql).splitlines():
        buf.append(line)
        if line.count("$$") % 2:
            in_dollar = not in_dollar
        if not in_dollar and line.rstrip().endswith(";"):
            out.append(re.sub(r"\s+", " ", "\n".join(buf)).strip())
            buf = []
    return out


def _all_statements() -> list[tuple[str, str]]:
    return [
        (p.name, s)
        for p in _migrations()
        for s in _statements(p.read_text(encoding="utf-8"))
    ]


def _mine() -> list[str]:
    return [s for name, s in _all_statements() if name == THIS]


def _guards() -> list[str]:
    return [s for name, s in _all_statements() if name == GUARDS]


def _newest_create_table() -> str:
    found = None
    for _, stmt in _all_statements():
        if re.match(
            rf"(?i)create table (if not exists )?(public\.)?{TABLE}\b", stmt
        ):
            found = stmt
    assert found is not None
    return found


def _split_columns(create: str) -> list[str]:
    body = create[create.index("(") + 1 : create.rindex(")")]
    parts, depth, cur = [], 0, ""
    for ch in body:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    parts.append(cur.strip())
    return parts


def _grants_to_role() -> list[str]:
    return [
        s
        for s in _mine()
        if re.match(r"(?i)grant\b", s) and re.search(rf"(?i)\bto {ROLE}\b", s)
    ]


def test_create_table_has_the_eight_columns():
    def squash(text):
        return re.sub(r"\s+", "", text.lower())

    cols = {}
    for part in _split_columns(_newest_create_table()):
        name, _, rest = part.partition(" ")
        cols[name] = squash(rest)
    expected = {k: squash(v) for k, v in EXPECTED_COLUMNS.items()}
    assert cols == expected


def test_status_check_is_exactly_complete_or_incomplete():
    create = _newest_create_table()
    match = re.search(r"(?i)check\s*\(\s*status in \(([^)]*)\)\s*\)", create)
    assert match is not None
    values = {v.strip().strip("'") for v in match.group(1).split(",")}
    assert values == {"complete", "incomplete"}


def test_rls_enabled_and_browser_roles_revoked():
    stmts = _mine()
    assert any(
        re.fullmatch(
            rf"(?i)alter table public\.{TABLE} enable row level security;", s
        )
        for s in stmts
    )
    assert any(
        re.fullmatch(
            rf"(?i)revoke all on public\.{TABLE} from anon, authenticated;", s
        )
        for s in stmts
    )


def test_policies_deny_browser_and_allow_role_and_service():
    creates = [s for s in _mine() if re.match(r"(?i)create policy", s)]
    deny = [s for s in creates if re.search(r"(?i)to anon, authenticated", s)]
    assert len(deny) == 1
    assert re.search(r"(?i)using \(false\) with check \(false\)", deny[0])
    service = [s for s in creates if re.search(r"(?i)to service_role", s)]
    assert len(service) == 1
    assert re.search(r"(?i)for all", service[0])
    assert re.search(r"(?i)using \(true\) with check \(true\)", service[0])
    sel = [
        s
        for s in creates
        if re.search(rf"(?i)on public\.{TABLE} for select to {ROLE}", s)
    ]
    ins = [
        s
        for s in creates
        if re.search(rf"(?i)on public\.{TABLE} for insert to {ROLE}", s)
    ]
    assert len(sel) == 1 and re.search(r"(?i)using \(true\)", sel[0])
    assert len(ins) == 1 and re.search(r"(?i)with check \(true\)", ins[0])
    assert len(creates) == 6
    for table in ("games", "teams"):
        own = [
            s
            for s in creates
            if re.search(
                rf'(?i)create policy "{table}_reddit_pulse_select" on public\.{table} '
                rf"for select to {ROLE} using \(true\);",
                s,
            )
        ]
        assert len(own) == 1


def test_every_create_policy_is_preceded_by_a_drop_policy_if_exists():
    stmts = _mine()
    for i, s in enumerate(stmts):
        m = re.match(r'(?i)create policy ("[^"]+") on public\.(\w+)', s)
        if m:
            assert stmts[i - 1].lower() == (
                f"drop policy if exists {m.group(1).lower()} on public.{m.group(2).lower()};"
            )


def test_role_is_created_nologin_and_idempotently_without_password():
    do = [s for s in _mine() if re.match(r"(?i)do \$\$", s)]
    assert len(do) == 1
    assert re.search(
        rf"(?i)if not exists \(select 1 from pg_roles where rolname ?= ?'{ROLE}'\) "
        rf"then create role {ROLE} nologin; end if;",
        do[0],
    )
    assert not re.search(r"(?i)password|\blogin\b(?<!nologin)", " ".join(_mine()))


INSERT_COLUMNS = {
    "week",
    "status",
    "total_calls",
    "failed_calls",
    "spend_usd",
    "monid_balance_usd",
    "topics",
}


def test_role_gets_exactly_the_expected_grants():
    selects, inserts, insert_grants, schema_usage, other = set(), {}, {}, 0, []
    for g in _grants_to_role():
        m = re.fullmatch(rf"(?i)grant (\w+) on (?:table )?public\.(\w+) to {ROLE};", g)
        col = re.fullmatch(
            rf"(?i)grant insert \(([^)]*)\) on (?:table )?public\.(\w+) to {ROLE};", g
        )
        if m and m.group(1).lower() == "select":
            selects.add(m.group(2))
        elif col:
            table = col.group(2)
            insert_grants[table] = insert_grants.get(table, 0) + 1
            inserts[table] = inserts.get(table, set()) | {c.strip().lower() for c in col.group(1).split(",")}
        elif re.fullmatch(rf"(?i)grant usage on schema public to {ROLE};", g):
            schema_usage += 1
        else:
            other.append(g)
    assert selects == EXPECTED_SELECTS
    assert insert_grants == {TABLE: 1}, "column grants add up, so a second INSERT grant widens the first"
    assert inserts == {TABLE: INSERT_COLUMNS}
    assert "run_at" not in inserts[TABLE]
    assert schema_usage == 1
    assert other == []


def test_role_has_statement_idle_and_connection_limits():
    mine = _mine()
    alters = [s for s in mine if re.match(rf"(?i)alter role {ROLE}\b", s)]
    assert sorted(a.lower() for a in alters) == sorted(
        [
            f"alter role {ROLE} set statement_timeout = '30s';",
            f"alter role {ROLE} set idle_in_transaction_session_timeout = '60s';",
            f"alter role {ROLE} connection limit 3;",
        ]
    )


def test_no_grant_to_role_anywhere_else_in_migrations_or_to_browser_roles():
    for name, stmt in _all_statements():
        if name == THIS:
            continue
        assert not re.search(rf"(?i)\b{ROLE}\b", stmt), (name, stmt)
        if name == GUARDS:
            continue
        assert not re.search(rf"(?i)\b{TABLE}\b", stmt), (name, stmt)
        assert not re.search(rf"(?i)\b{TRIGGER_FN}\b", stmt), (name, stmt)
    for g in (s for s in _mine() if re.match(r"(?i)grant\b", s)):
        grantee = re.split(r"(?i)\sto\s", g)[-1]
        assert not re.search(r"(?i)\b(public|anon|authenticated)\b", grantee), g


def test_no_later_schema_wide_grant_reopens_the_table():
    """A grant ON ALL TABLES IN SCHEMA public never names the table, so the test above cannot see it."""
    later = [p.name for p in _migrations() if p.name > THIS]
    for name, stmt in _all_statements():
        if name not in later or not re.match(r"(?i)grant\b", stmt):
            continue
        if re.search(r'(?i)\bon all tables in schema "?public"?', stmt):
            grantee = re.split(r"(?i)\sto\s", stmt)[-1]
            assert not re.search(r"(?i)\b(public|anon|authenticated)\b", grantee), (name, stmt)


# --------------------------------------------------------------------------- #
# The guards migration
# --------------------------------------------------------------------------- #

EXPECTED_CHECKS = {
    "reddit_pulse_weeks_week_format": "week ~ '^[0-9]{4}-W(0[1-9]|[1-4][0-9]|5[0-3])$'",
    "reddit_pulse_weeks_topics_shape": "jsonb_typeof(topics) = 'array' AND octet_length(topics::text) <= 16384",
    "reddit_pulse_weeks_call_counts": "total_calls >= 0 AND failed_calls >= 0 AND failed_calls <= total_calls",
    "reddit_pulse_weeks_spend_not_negative": "spend_usd >= 0 AND spend_usd <> 'NaN'",
    "reddit_pulse_weeks_balance_not_negative": (
        "monid_balance_usd IS NULL OR (monid_balance_usd >= 0 AND monid_balance_usd <> 'NaN')"
    ),
}
PHOENIX_WEEK = "to_char(statement_timestamp() AT TIME ZONE 'America/Phoenix', 'IYYY\"-W\"IW')"
# Every character Python's str.strip() removes, as the E-string escapes the trigger trims.
WHITESPACE_ESCAPES = (
    r" \t\n\u000b\f\r\u001c\u001d\u001e\u001f\u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005"
    r"\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
)
CONTROL_PATTERN = r"[\u0001-\u001f\u007f-\u009f]"
SUBREDDIT_PATTERN = "(^|[^a-z0-9_])r/[a-z0-9_]"
SCORE_ERROR = (
    "RAISE EXCEPTION 'reddit_pulse_weeks: topic score must be a number from -1000000 to 1000000' "
    "USING ERRCODE = 'check_violation';"
)
FORBIDDEN_IN_LABEL = ("u/", "reddit.com", "redd.it", "/comments/", "http", "www.")
SHAPE_ERROR = (
    "RAISE EXCEPTION 'reddit_pulse_weeks: each topic must have exactly label, threads, comments and score' "
    "USING ERRCODE = 'check_violation';"
)
EXPECTED_TRIGGER_BODY = (
    "DECLARE topic pg_catalog.jsonb; lowered pg_catalog.text; "
    f"BEGIN IF NEW.week IS DISTINCT FROM {PHOENIX_WEEK} THEN "
    "RAISE EXCEPTION 'reddit_pulse_weeks takes only the current Arizona ISO week' "
    "USING ERRCODE = 'check_violation'; END IF; "
    "IF octet_length(NEW.topics::pg_catalog.text) > 16384 THEN "
    "RAISE EXCEPTION 'reddit_pulse_weeks: topics must stay within 16384 bytes' "
    "USING ERRCODE = 'check_violation'; END IF; "
    "IF jsonb_typeof(NEW.topics) = 'array' THEN "
    "FOR topic IN SELECT jsonb_array_elements(NEW.topics) LOOP "
    f"IF jsonb_typeof(topic) IS DISTINCT FROM 'object' THEN {SHAPE_ERROR} END IF; "
    "IF NOT topic ?& ARRAY['label', 'threads', 'comments', 'score'] "
    f"OR (SELECT count(*) FROM jsonb_object_keys(topic)) <> 4 THEN {SHAPE_ERROR} END IF; "
    "IF jsonb_typeof(topic -> 'label') IS DISTINCT FROM 'string' "
    f"OR btrim(topic ->> 'label', E'{WHITESPACE_ESCAPES}') = '' THEN "
    "RAISE EXCEPTION 'reddit_pulse_weeks: topic label must be a non-empty string' "
    "USING ERRCODE = 'check_violation'; END IF; "
    f"IF (topic ->> 'label') ~ '{CONTROL_PATTERN}' THEN "
    "RAISE EXCEPTION 'reddit_pulse_weeks: topic label must not hold control characters' "
    "USING ERRCODE = 'check_violation'; END IF; "
    "lowered := translate(topic ->> 'label', 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'); "
    "IF length(lowered) > 80 "
    "OR strpos(lowered, 'u/') > 0 OR strpos(lowered, 'reddit.com') > 0 OR strpos(lowered, 'redd.it') > 0 "
    "OR strpos(lowered, '/comments/') > 0 OR strpos(lowered, 'http') > 0 OR strpos(lowered, 'www.') > 0 "
    f"OR lowered ~ '{SUBREDDIT_PATTERN}' THEN "
    "RAISE EXCEPTION 'reddit_pulse_weeks: topic label is too long or carries a username or link' "
    "USING ERRCODE = 'check_violation'; END IF; "
    "IF jsonb_typeof(topic -> 'threads') IS DISTINCT FROM 'number' OR (topic ->> 'threads') !~ '^[0-9]+$' "
    "OR jsonb_typeof(topic -> 'comments') IS DISTINCT FROM 'number' OR (topic ->> 'comments') !~ '^[0-9]+$' THEN "
    "RAISE EXCEPTION 'reddit_pulse_weeks: topic threads and comments must be whole numbers, 0 or more' "
    "USING ERRCODE = 'check_violation'; END IF; "
    f"IF jsonb_typeof(topic -> 'score') IS DISTINCT FROM 'number' THEN {SCORE_ERROR} END IF; "
    f"IF abs((topic -> 'score')::pg_catalog.numeric) > 1000000 THEN {SCORE_ERROR} END IF; "
    "END LOOP; END IF; RETURN NEW; END"
)


def _top_level_parts(text: str) -> list[str]:
    """Split on commas outside parentheses and string literals."""
    parts, depth, quoted, cur = [], 0, False, ""
    for ch in text:
        if ch == "'":
            quoted = not quoted
        elif not quoted and ch == "(":
            depth += 1
        elif not quoted and ch == ")":
            depth -= 1
        if ch == "," and depth == 0 and not quoted:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    parts.append(cur.strip())
    return parts


def _guard_subcommands() -> list[str]:
    alters = [s for s in _guards() if re.match(rf"(?i)alter table public\.{TABLE}\b", s)]
    assert len(alters) == 1
    body = re.sub(rf"(?i)^alter table public\.{TABLE}\s+", "", alters[0]).rstrip(";")
    return _top_level_parts(body)


def test_the_guards_file_holds_only_the_checks_and_the_trigger():
    kinds = [re.match(r"(?i)(create or replace function|\w+ \w+)", s).group(1).lower() for s in _guards()]
    assert kinds == [
        "alter table",
        "create or replace function",
        "revoke all",
        "drop trigger",
        "create trigger",
    ]
    assert not any(re.match(r"(?i)grant\b", s) for s in _guards())


def test_each_check_is_dropped_and_added_with_exactly_its_expression():
    added, dropped = {}, set()
    for part in _guard_subcommands():
        drop = re.fullmatch(r"(?i)drop constraint if exists (\w+)", part)
        add = re.fullmatch(r"(?i)add constraint (\w+) check \((.*)\)", part)
        assert drop or add, part
        if drop:
            dropped.add(drop.group(1))
        else:
            assert add.group(1) in dropped, f"{add.group(1)} is added without being dropped first"
            added[add.group(1)] = add.group(2)
    assert added == EXPECTED_CHECKS
    assert dropped == set(EXPECTED_CHECKS)


def test_the_week_check_is_the_pattern_finish_validates():
    from scripts.reddit_pulse.finish import WEEK_PATTERN

    regex = re.fullmatch(r"week ~ '(.*)'", EXPECTED_CHECKS["reddit_pulse_weeks_week_format"]).group(1)
    assert regex == WEEK_PATTERN.pattern


def _trigger_function() -> tuple[str, str]:
    (fn,) = [s for s in _guards() if re.match(r"(?i)create or replace function", s)]
    return fn, re.search(r"(?s)\$\$(.*)\$\$", fn).group(1).strip()


def test_the_trigger_refuses_any_week_but_the_current_arizona_one_and_any_topic_finish_would_refuse():
    _, body = _trigger_function()
    assert body == EXPECTED_TRIGGER_BODY


def _function_settings() -> dict[str, str]:
    """The SET clauses between SECURITY INVOKER and AS, as written."""
    fn, _ = _trigger_function()
    header = re.fullmatch(
        rf"(?is)create or replace function public\.{TRIGGER_FN}\(\) returns trigger "
        r"language plpgsql security invoker (.*?) as \$\$ .*",
        fn,
    )
    assert header, fn
    clauses = re.split(r"(?i)\s*\bset\s+", header.group(1))
    assert clauses[0] == "", header.group(1)
    return dict(re.fullmatch(r"(\"?\w+\"?) = (.+)", clause).groups() for clause in clauses[1:])


def test_the_trigger_sets_exactly_its_three_settings():
    fn, _ = _trigger_function()
    assert _function_settings() == {
        "search_path": "pg_catalog, pg_temp",
        '"TimeZone"': "'UTC'",
        "standard_conforming_strings": "on",
    }
    assert not re.search(r"(?i)security definer", fn)


def test_the_trigger_puts_pg_temp_last_and_qualifies_every_type():
    """With pg_temp left off the path it is searched first for types, so a temporary `text` domain
    could decide the size check; listed last, and with every type qualified, it cannot."""
    _, body = _trigger_function()
    assert _function_settings()["search_path"] == "pg_catalog, pg_temp"
    assert re.findall(r"::\s*([\w.]+)", body) == ["pg_catalog.text", "pg_catalog.numeric"]
    declare = re.fullmatch(r"(?s)DECLARE (.*?) BEGIN .*", body).group(1)
    assert [d.split()[1] for d in declare.rstrip(";").split("; ")] == ["pg_catalog.jsonb", "pg_catalog.text"]


def test_the_trigger_reads_the_arizona_week_without_the_sessions_time_zone():
    """A date cast to the timestamptz to_char needs goes through the session's zone, which a crafted
    POSIX zone can push into the next week; the trigger pins UTC and formats the Arizona timestamp
    itself, which reads no zone."""
    _, body = _trigger_function()
    assert _function_settings()['"TimeZone"'] == "'UTC'"
    assert re.findall(r"to_char\((.*?), 'IYYY", body) == ["statement_timestamp() AT TIME ZONE 'America/Phoenix'"]
    assert not re.search(r"(?i)\bdate\b", body)


def test_the_trigger_reads_its_patterns_with_standard_strings():
    """With standard_conforming_strings off, a backslash in a plain literal is a string escape, so a
    regex escape would not reach the regex engine as written."""
    _, body = _trigger_function()
    assert _function_settings()["standard_conforming_strings"] == "on"
    assert re.findall(r"(?<![E\w])'([^']*\\[^']*)'", body) == [CONTROL_PATTERN]


def test_the_trigger_checks_the_size_before_reading_any_topic():
    _, body = _trigger_function()
    size = body.index("IF octet_length(NEW.topics::pg_catalog.text) > 16384 THEN")
    assert body.index(PHOENIX_WEEK) < size < body.index("FOR topic IN")
    assert EXPECTED_CHECKS["reddit_pulse_weeks_topics_shape"].endswith("octet_length(topics::text) <= 16384")


def test_the_week_is_read_at_the_statement_not_the_transaction_start():
    _, body = _trigger_function()
    assert "statement_timestamp()" in body
    assert not re.search(r"(?i)\bnow\(\)|current_timestamp|transaction_timestamp", body)


def test_the_trigger_label_rules_are_the_ones_finish_applies():
    from scripts.reddit_pulse import finish

    _, body = _trigger_function()
    assert tuple(re.findall(r"strpos\(lowered, '([^']*)'\) > 0", body)) == FORBIDDEN_IN_LABEL
    assert finish.FORBIDDEN_IN_LABEL == FORBIDDEN_IN_LABEL
    # Python's ASCII \b before a word character is "start or a character outside [a-z0-9_]" once
    # ASCII letters are lowered, which both sides do and nothing else.
    assert re.findall(r"lowered ~ '([^']*)'", body) == [SUBREDDIT_PATTERN]
    assert finish.SUBREDDIT_IN_LABEL.pattern == r"\br/[a-z0-9_]"
    assert finish.SUBREDDIT_IN_LABEL.flags & re.ASCII
    assert "lowered := translate(topic ->> 'label', 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz');" in (
        body
    )
    assert "\u212a".translate(finish.ASCII_LOWER) == "\u212a" and "AZ".translate(finish.ASCII_LOWER) == "az"
    assert re.findall(r"length\(lowered\) > (\d+)", body) == ["80"]
    assert finish.MAX_LABEL_CHARS == 80
    keys = re.search(r"ARRAY\[([^\]]*)\]", body).group(1)
    assert {k.strip(" '") for k in keys.split(",")} == {"label", "threads", "comments", "score"}
    assert finish.TOPIC_KEYS == {"label", "threads", "comments", "score"}


def test_the_trigger_runs_before_every_insert_and_is_recreated_idempotently():
    stmts = _guards()
    creates = [s for s in stmts if re.match(r"(?i)create trigger", s)]
    assert creates == [
        f"CREATE TRIGGER {TRIGGER_FN} BEFORE INSERT ON public.{TABLE} "
        f"FOR EACH ROW EXECUTE FUNCTION public.{TRIGGER_FN}();"
    ]
    i = stmts.index(creates[0])
    assert stmts[i - 1] == f"DROP TRIGGER IF EXISTS {TRIGGER_FN} ON public.{TABLE};"


def test_nobody_can_call_the_trigger_function_directly():
    revokes = [s for s in _guards() if re.match(r"(?i)revoke", s)]
    assert revokes == [
        f"REVOKE ALL ON FUNCTION public.{TRIGGER_FN}() FROM PUBLIC, anon, authenticated, service_role;"
    ]


def test_the_trigger_trims_exactly_what_finish_strips():
    _, body = _trigger_function()
    assert re.findall(r"btrim\(topic ->> 'label', E'([^']*)'\)", body) == [WHITESPACE_ESCAPES]
    trimmed = set(WHITESPACE_ESCAPES.encode("ascii").decode("unicode_escape"))
    assert trimmed == {chr(c) for c in range(0x110000) if chr(c).isspace()}


def test_the_trigger_refuses_the_control_characters_finish_refuses():
    """jsonb cannot hold NUL at all, so the trigger's class starts at 1 and finish's at 0."""
    from scripts.reddit_pulse import finish

    _, body = _trigger_function()
    assert re.findall(r"\(topic ->> 'label'\) ~ '([^']*)'", body) == [CONTROL_PATTERN]
    assert finish.CONTROL_IN_LABEL.pattern == r"[\x00-\x1f\x7f-\x9f]"
    trigger = re.compile(CONTROL_PATTERN)
    points = [c for c in range(0x110000) if not 0xD800 <= c <= 0xDFFF]
    assert {c for c in points if trigger.search(chr(c))} == set(range(0x01, 0x20)) | set(range(0x7F, 0xA0))
    assert {c for c in points if finish.CONTROL_IN_LABEL.search(chr(c))} == set(range(0x00, 0x20)) | set(
        range(0x7F, 0xA0)
    )


def test_the_trigger_reads_a_subreddit_as_finish_does_whatever_comes_before_it():
    from scripts.reddit_pulse import finish

    trigger = re.compile(SUBREDDIT_PATTERN)
    for c in [c for c in range(0x3100) if not 0xD800 <= c <= 0xDFFF] + [0x212A, 0x1D400]:
        for label in (chr(c) + "r/x", chr(c) + "R/x", "r/" + chr(c)):
            lowered = label.translate(finish.ASCII_LOWER)
            assert bool(trigger.search(lowered)) == bool(finish.SUBREDDIT_IN_LABEL.search(lowered)), hex(c)


def test_the_trigger_bounds_the_score_as_finish_does():
    from scripts.reddit_pulse import finish

    _, body = _trigger_function()
    assert re.findall(r"abs\(\(topic -> 'score'\)::pg_catalog\.numeric\) > (\d+)", body) == ["1000000"]
    assert finish.MAX_SCORE == 1000000
