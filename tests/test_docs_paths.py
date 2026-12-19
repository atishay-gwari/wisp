# tests/test_docs_paths.py — every repo path written in backticks in the docs must exist.
# Rule: a "path" is a backticked token with a known extension (.py .md .json .yml .txt .ini) or a trailing "/" and no spaces.
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCS = ["docs/MAP.md", "ARCHITECTURE.md", "CLAUDE.md"]
_TOKEN = re.compile(r"`([A-Za-z0-9_./\-]+)`")
_EXT = (".py", ".md", ".json", ".yml", ".txt", ".ini")
_IGNORE = {".env", "logs/app.log", "bench/_dry.csv", "sessions.json"}   # not in git / generated


def _paths(text):
    for tok in _TOKEN.findall(text):
        if tok in _IGNORE or tok.startswith(("/", "C:")) or "/." in tok:
            continue
        if tok.endswith("/") or ("/" in tok and tok.endswith(_EXT)) or tok.endswith(_EXT):
            yield tok


@pytest.mark.parametrize("doc", DOCS)
def test_backticked_paths_exist(doc):
    text = (ROOT / doc).read_text(encoding="utf-8")
    missing = [p for p in _paths(text) if not (ROOT / p.rstrip("/")).exists()]
    assert not missing, f"{doc} mentions paths that do not exist: {missing}"
