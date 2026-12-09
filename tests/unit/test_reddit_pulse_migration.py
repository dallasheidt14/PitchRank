"""Pin the Reddit Pulse history table and its narrow role.

ci.yml applies no migrations, so these text assertions stand in for execution. They cover
the shapes whose loss is silent: a browser-role grant on the table (pg_default_acl hands
anon DML on every new public relation here), the role gaining UPDATE/DELETE or a wider
SELECT set, and a later migration changing either.

Every assertion runs on comment-stripped SQL scoped to one statement. Not detected: a
grant issued from dynamic SQL (`EXECUTE format(...)`).
"""

import re
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"
THIS = "20261210120000_reddit_pulse_weeks.sql"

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
    selects, inserts, schema_usage, other = set(), {}, 0, []
    for g in _grants_to_role():
        m = re.fullmatch(rf"(?i)grant (\w+) on (?:table )?public\.(\w+) to {ROLE};", g)
        col = re.fullmatch(
            rf"(?i)grant insert \(([^)]*)\) on (?:table )?public\.(\w+) to {ROLE};", g
        )
        if m and m.group(1).lower() == "select":
            selects.add(m.group(2))
        elif col:
            inserts[col.group(2)] = {c.strip().lower() for c in col.group(1).split(",")}
        elif re.fullmatch(rf"(?i)grant usage on schema public to {ROLE};", g):
            schema_usage += 1
        else:
            other.append(g)
    assert selects == EXPECTED_SELECTS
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
        assert not re.search(rf"(?i)\b{TABLE}\b", stmt), (name, stmt)
    for g in (s for s in _mine() if re.match(r"(?i)grant\b", s)):
        grantee = re.split(r"(?i)\sto\s", g)[-1]
        assert not re.search(r"(?i)\b(public|anon|authenticated)\b", grantee), g
