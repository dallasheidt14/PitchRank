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


def test_cli_glob_finds_the_three_known_clis():
    assert {"collect", "evidence", "finish"} <= set(_cli_modules())


def test_skill_names_every_cli_module_on_disk():
    _, body = _frontmatter(SKILL)
    for stem in _cli_modules():
        assert f"python -m scripts.reddit_pulse.{stem}" in body, stem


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
