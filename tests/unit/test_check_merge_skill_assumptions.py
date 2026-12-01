"""The merge skill's check on revert_team_merge's body. The real migrations and spelling variants of a
fixture hold; every rewrite that changes what the function does must fail, so a check that cannot fail
is caught here instead of being trusted."""

import os
import sys

import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import scripts.check_merge_skill_assumptions as checker  # noqa: E402

DEFINED = "revert_team_merge is defined in a migration whose body can be read"
BODY = "revert_team_merge's body is the one pipeline-gotchas 'Reverting' was written against"
# Digest of GOOD's normalised body, written out so a change to the normalisation fails the variants.
GOOD_DIGEST = "723a1d52dec7cefa77b0e99fc7aef06b5151e391d36f4ef7b9ab9a67b29bdd67"

GOOD = """
CREATE OR REPLACE FUNCTION revert_team_merge(p_merge_id UUID, p_reverted_by TEXT, p_reason TEXT DEFAULT NULL)
RETURNS JSONB AS $$
BEGIN
    SELECT ARRAY_AGG(DISTINCT provider_id) INTO v_ids
    FROM (
        SELECT home_provider_id AS provider_id FROM games WHERE home_team_master_id = v_dep
        UNION
        SELECT away_provider_id FROM games WHERE away_team_master_id = v_dep
    ) sub WHERE provider_id IS NOT NULL;
    UPDATE team_alias_map
    SET team_id_master = v_dep
    WHERE team_id_master = v_can
      AND provider_team_id = ANY(v_ids);
    DELETE FROM team_merge_map WHERE id = p_merge_id;
    RETURN '{}'::jsonb;
END;
$$ LANGUAGE plpgsql;
"""

REAL_UPDATE = "    UPDATE team_alias_map\n    SET team_id_master = v_dep"


def _result(tmp_path, *files, expected=GOOD_DIGEST):
    for name, text in files:
        (tmp_path / name).write_text(text, encoding="utf-8")
    result = checker.Result()
    checker.check_revert_rpc_alias_rule(result, tmp_path, expected)
    return result


def _failed(tmp_path, *files):
    return {a["name"] for a in _result(tmp_path, *files).failures}


def test_holds_on_the_repository_migrations():
    result = checker.Result()
    checker.check_revert_rpc_alias_rule(result)
    assert [a["name"] for a in result.assertions] == [BODY]
    assert result.failures == []


def test_the_fixture_has_the_pinned_digest(tmp_path):
    assert _failed(tmp_path, ("20251208000003_revert.sql", GOOD)) == set()


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("    UPDATE team_alias_map", "    -- a comment, even one naming provider_id\n    UPDATE team_alias_map"),
        ("    UPDATE team_alias_map", "    /* a block\n       comment */ UPDATE team_alias_map"),
        ("    DELETE FROM", "\n\n        DELETE   FROM"),
        ("UPDATE team_alias_map", "UPDATE public.team_alias_map"),
        ("FROM games WHERE home", "FROM public.games WHERE home"),
        ("FUNCTION revert_team_merge(", 'FUNCTION public."revert_team_merge"('),
        ("AS $$", "AS $fn1$"),
    ],
    ids=["line-comment", "block-comment", "whitespace", "public-table", "public-games", "quoted-name", "tagged-quote"],
)
def test_spelling_variants_hold(tmp_path, old, new):
    variant = GOOD.replace(old, new)
    if old == "AS $$":
        variant = variant.replace("$$ LANGUAGE", "$fn1$ LANGUAGE")
    assert variant != GOOD
    assert _failed(tmp_path, ("20251208000003_revert.sql", variant)) == set()


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("ANY(v_ids);", "ANY(v_ids) AND provider_id = v_prov;"),
        ("ANY(v_ids);", "ANY(v_ids) OR team_id_master IS NULL;"),
        ("ANY(v_ids);", "ANY(v_ids) AND review_status = 'approved';"),
        ("SET team_id_master = v_dep", "SET team_id_master = v_can"),
        ("WHERE team_id_master = v_can", "WHERE team_id_master = v_dep"),
        ("home_team_master_id = v_dep", "home_team_master_id = v_can"),
        ("SELECT away_provider_id FROM", "SELECT home_provider_id FROM"),
        (REAL_UPDATE, "    UPDATE team_alias_map SET team_id_master = v_dep WHERE id = v_x;\n" + REAL_UPDATE),
        ("    DELETE FROM", "    UPDATE public.games SET home_team_master_id = v_dep WHERE id = v_g;\n    DELETE FROM"),
        ("    DELETE FROM", "    PERFORM link_game_team(v_g, v_dep, TRUE);\n    DELETE FROM"),
        (REAL_UPDATE, "    IF v_dep IS NULL THEN RETURN '{}'::jsonb; END IF;\n" + REAL_UPDATE),
        ("    DELETE FROM", "    EXECUTE format('DELETE FROM %I', 'team_alias_map');\n    DELETE FROM"),
    ],
    ids=[
        "provider-filter",
        "or-joined",
        "narrowing-conjunct",
        "set-to-survivor",
        "where-on-restored",
        "games-read-on-survivor",
        "wrong-side-read",
        "second-update-first",
        "writes-public-games",
        "delegated-game-write",
        "early-return",
        "dynamic-sql",
    ],
)
def test_each_rewrite_fails(tmp_path, old, new):
    assert old in GOOD
    assert _failed(tmp_path, ("20251208000003_revert.sql", GOOD.replace(old, new))) == {BODY}


def test_the_newest_definition_decides(tmp_path):
    broken = GOOD.replace("ANY(v_ids);", "ANY(v_ids) AND provider_id = v_prov;")
    assert _failed(tmp_path, ("20250101000000_old.sql", GOOD), ("20260101000000_new.sql", broken)) == {BODY}


def test_an_older_broken_definition_is_superseded(tmp_path):
    broken = GOOD.replace("ANY(v_ids);", "ANY(v_ids) AND provider_id = v_prov;")
    assert _failed(tmp_path, ("20250101000000_old.sql", broken), ("20260101000000_new.sql", GOOD)) == set()


def test_a_quoted_newer_definition_is_found(tmp_path):
    broken = GOOD.replace("ANY(v_ids);", "ANY(v_ids) AND provider_id = v_prov;")
    broken = broken.replace("FUNCTION revert_team_merge(", 'FUNCTION public."revert_team_merge"(')
    assert _failed(tmp_path, ("20250101000000_old.sql", GOOD), ("20260101000000_new.sql", broken)) == {BODY}


def test_a_commented_out_newer_definition_is_ignored(tmp_path):
    decoy = "/*\n" + GOOD.replace("ANY(v_ids);", "ANY(v_ids) AND provider_id = v_prov;") + "\n*/"
    assert _failed(tmp_path, ("20250101000000_old.sql", GOOD), ("20260101000000_new.sql", decoy)) == set()


def test_a_missing_function_fails(tmp_path):
    result = _result(tmp_path, ("20250101000000_other.sql", "CREATE TABLE x (id int);"))
    assert {a["name"] for a in result.failures} == {DEFINED}
    assert "no migration defines it" in result.failures[0]["detail"]


@pytest.mark.parametrize("cut", ["$$ LANGUAGE plpgsql;", "AS $$"], ids=["no-closing-quote", "no-opening-quote"])
def test_an_unreadable_body_fails_under_its_own_name(tmp_path, cut):
    result = _result(tmp_path, ("20251208000003_revert.sql", GOOD.replace(cut, "")))
    assert {a["name"] for a in result.failures} == {DEFINED}
    assert "could not be parsed" in result.failures[0]["detail"]
