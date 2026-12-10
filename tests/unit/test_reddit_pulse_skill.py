import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = ROOT / ".claude/skills/reddit-pulse"
SKILL = SKILL_DIR / "SKILL.md"
READOUT_FORMAT = SKILL_DIR / "references/readout-format.md"
SEO_SKILL = ROOT / ".claude/skills/seo/SKILL.md"
PACKAGE = ROOT / "scripts/reddit_pulse"


def _frontmatter(path):
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, f"{path.name} has no frontmatter"
    return yaml.safe_load(match.group(1)), text[match.end():]


def _cli_modules():
    return sorted(
        path.stem
        for path in PACKAGE.glob("*.py")
        if 'if __name__ == "__main__"' in path.read_text(encoding="utf-8")
    )


def test_frontmatter_names_the_skill_and_both_triggers():
    meta, _ = _frontmatter(SKILL)
    assert meta["name"] == "reddit-pulse"
    description = meta["description"].lower()
    assert "reddit pulse" in description
    assert "what are parents saying about" in description


def test_cli_glob_finds_the_four_known_clis():
    assert {"collect", "details", "evidence", "finish"} <= set(_cli_modules())


def test_skill_names_every_cli_module_on_disk():
    _, body = _frontmatter(SKILL)
    for stem in _cli_modules():
        assert f"python -m scripts.reddit_pulse.{stem}" in body, stem


SQL_WORDS = re.compile(r"(?i)\b(select|insert|update|delete)\b|^\s*with\b", re.M)


def test_evidence_sql_only_ever_arrives_in_a_file_the_write_tool_wrote():
    """Reddit-derived names end up in queries, so no query text may pass through a shell: every
    evidence call reads its SQL from <tmp>/q.sql, and no shell block or heredoc carries SQL."""
    _, body = _frontmatter(SKILL)
    uses = re.findall(r"python -m scripts\.reddit_pulse\.evidence[^`\n]*", body)
    assert len(uses) >= 3
    for use in uses:
        assert use == 'python -m scripts.reddit_pulse.evidence --sql-file "<tmp>/q.sql"', use
    assert not re.search(r"--sql(?!-file)", body)
    assert "<<" not in body
    blocks = re.findall(r"(?ms)^\s*```(\w*)\n(.*?)^\s*```", body)
    for lang, text in blocks:
        if lang != "sql":
            assert not SQL_WORDS.search(text), text
    assert any(lang == "sql" for lang, _ in blocks)


WRITE_VERBS = re.compile(r"(?i)\b(write|writing|written|rewrite|fix|edit|create|save|put)\b")


def _sentences(body):
    """Sentences, with each table cell on its own and line breaks folded into spaces."""
    return [
        sentence
        for paragraph in re.split(r"\n\s*\n", body)
        for cell in paragraph.split("|")
        for sentence in re.split(r"(?<=[.!?])\s+", " ".join(cell.split()))
    ]


def test_every_temp_file_the_agent_writes_is_written_with_the_write_tool():
    """shortlist.json carries Reddit links and q.sql and readout.json carry Reddit-derived names, so
    no shell may write them: every sentence telling the agent to write or fix one says how."""
    _, body = _frontmatter(SKILL)
    outputs = {
        name
        for stem in _cli_modules()
        for name in re.findall(r"-> <tmp>/([\w.]+)", (PACKAGE / f"{stem}.py").read_text(encoding="utf-8"))
    }
    assert outputs == {"collection.json", "topic.json", "details.json"}
    written = set(re.findall(r"<tmp>/([\w.]+)", body)) - outputs
    assert written == {"shortlist.json", "q.sql", "readout.json"}
    for name in sorted(written):
        instructions = [s for s in _sentences(body) if f"<tmp>/{name}" in s and WRITE_VERBS.search(s)]
        assert instructions, name
        for sentence in instructions:
            assert "with the Write tool" in sentence, sentence


def test_the_skill_runs_no_inline_python_programs():
    _, body = _frontmatter(SKILL)
    assert not re.search(r"python -\s", body)
    assert "<<'EOF'" not in body


def test_weekly_mode_comes_before_topic_mode_before_rules():
    _, body = _frontmatter(SKILL)
    weekly = body.index("## Weekly mode")
    topic = body.index("## Topic mode")
    rules = body.index("## Rules")
    assert weekly < topic < rules


def test_bootroom_appears_only_as_an_exclusion():
    lines = [
        line
        for path in sorted(SKILL_DIR.rglob("*.md"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if "bootroom" in line.lower()
    ]
    assert lines, "the skill must state the r/bootroom exclusion"
    for line in lines:
        assert re.search(r"\b(exclude|excluded|never|not)\b", line, re.IGNORECASE), line


def test_readout_format_lists_the_four_sections_and_search_terms():
    text = READOUT_FORMAT.read_text(encoding="utf-8")
    for heading in (
        "Reply opportunities",
        "Blog ideas",
        "Mentions",
        "Site ideas",
        "Proposed new search terms",
    ):
        assert heading in text, heading


def test_skill_files_use_the_right_domain():
    for path in sorted(SKILL_DIR.rglob("*.md")):
        text = path.read_text(encoding="utf-8")
        assert "pitchrank.com" not in text.lower(), path.name


def test_seo_skill_links_reddit_pulse_and_the_optional_backlog_fields():
    text = SEO_SKILL.read_text(encoding="utf-8")
    assert "/reddit-pulse" in text
    for field in ('source: "reddit"', "parent_questions", "reddit_weeks"):
        assert field in text, field
