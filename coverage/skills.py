"""Skills list (issue #7): load data/skills.json and find skill mentions in text.

Matching rule from AGENTS.md: case-insensitive, whole words, for the skill name and
every alias. The canonical name always comes from "skill" (so "Postgres" counts as
PostgreSQL). "Whole word" here means the term is not glued to other letters or digits,
so "SQL" does not match inside "PostgreSQL" or "NoSQL", and "JS" does not match inside
"Node.js".
"""
from __future__ import annotations

import json
import re
from pathlib import Path

SKILLS_FILE = Path(__file__).resolve().parent / "data" / "skills.json"


def load_skills(path: Path = SKILLS_FILE) -> list[dict]:
    """Return [{"skill": str, "aliases": [str]}] in file order."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def term_pattern(term: str) -> re.Pattern:
    # Not preceded by a letter, digit, "_" or "." (so ".js" in "Node.js" is not "JS");
    # not followed by a letter/digit/"_", or by "." plus a letter/digit (so "Node.js" is not "Node").
    return re.compile(r"(?<![\w.])" + re.escape(term) + r"(?![\w]|\.\w)", re.IGNORECASE)


def find_skills(text: str, skills: list[dict]) -> dict[str, list[str]]:
    """Map each canonical skill found in `text` to the exact words that matched, in text order."""
    found: dict[str, list[str]] = {}
    for entry in skills:
        hits: list[tuple[int, str]] = []
        for term in [entry["skill"], *entry["aliases"]]:
            hits.extend((m.start(), m.group(0)) for m in term_pattern(term).finditer(text))
        if hits:
            found[entry["skill"]] = [words for _, words in sorted(hits)]
    return found
