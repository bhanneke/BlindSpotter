"""Small shared helpers: workspace paths, settings, hashing, time, JSON."""

from __future__ import annotations

import hashlib
import json
import os
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

DEFAULT_DIR = Path(os.environ.get("BLINDSPOTTER_DIR", Path.home() / ".blindspotter"))

DEFAULT_SETTINGS = """# blindspotter settings. Edit and rerun; every stage reads this file.

[sources]
# Claude Code: live transcripts and prompt history (and the backup folder below, if you set one up).
# Paths: use forward slashes (C:/Users/you/.claude) or single quotes ('C:\\Users\\you\\.claude');
# backslashes inside double quotes are escape characters in this file format.
claude_code = true
claude_dir = "~/.claude"
# OpenAI Codex CLI / desktop sessions.
codex = true
codex_dir = "~/.codex"
# Chat exports (ChatGPT or claude.ai): put each export .zip or conversations.json into the exports folder of
# this workspace (see `blindspotter backup --help`). Leave empty to read none.
exports = true
# Leave out sessions whose working folder contains any of these strings (for example automated jobs).
exclude_paths = []

[window]
# Local dates, inclusive; empty = everything that exists.
start = ""
end = ""
timezone = "local"

[judge]
# Who codes the prompts:
#   "claude-cli"  your own Claude Code login (claude -p); no API key needed
#   "anthropic"   Anthropic API, key in ANTHROPIC_API_KEY
#   "openai"      OpenAI API, key in OPENAI_API_KEY
#   "openrouter"  OpenRouter, key in OPENROUTER_API_KEY (any model it lists)
# Your prompt texts are sent to this provider. Nothing is sent without --go.
backend = "claude-cli"
model = "haiku"
batch = 20
workers = 2
max_chars = 6000
context_chars = 1500
seed = 2026

[analysis]
seed = 2026
bootstrap = 2000
decision_min_degree = 2
reversal_window_days = 14
reversal_max_candidates = 8
min_prompts_per_model = 100
# Repeat checks compare the last this-many days with everything before.
recent_days = 30

[robustness]
# `blindspotter robustness --go` recodes random samples with other judges and reports how far they agree with the
# main run (Cohen's kappa per pair, Fleiss' kappa for all) and what each judge's headline numbers would be.
# A rerun of the main model with another batch seed and its own cache key tests whether the judge agrees with itself.
# A judge identical to the main run (same backend, model and suffix) is skipped: it would only echo cached answers.
seed = 2026
n_prompts = 400
n_replies = 200
n_uptake = 200
judges = [
  { tag = "rerun", seed = 7, fingerprint_suffix = "#replicate-1" },   # the main model again, other batches
  { tag = "sonnet", backend = "claude-cli", model = "sonnet" },
]
"""

DEFAULT_ROBUSTNESS = {"seed": 2026, "n_prompts": 400, "n_replies": 200, "n_uptake": 200, "judges": [
    {"tag": "rerun", "seed": 7, "fingerprint_suffix": "#replicate-1"},
    {"tag": "sonnet", "backend": "claude-cli", "model": "sonnet"}]}


class Workspace:
    """All files of one user's analysis live in one folder (default ~/.blindspotter)."""

    def __init__(self, root: Path | str | None = None):
        self.root = Path(root or DEFAULT_DIR).expanduser()
        self.settings_file = self.root / "settings.toml"
        self.data = self.root / "data"
        self.cache = self.root / "data" / "judge_cache"
        self.exports = self.root / "exports"
        self.backup = self.root / "backup"
        self.reports = self.root / "reports"
        self.validation = self.root / "validation"
        self.predictions = self.root / "predictions.json"
        self.ledger = self.data / "judge_ledger.jsonl"

    def make(self) -> None:
        for p in (self.root, self.data, self.cache, self.exports, self.reports, self.validation):
            p.mkdir(parents=True, exist_ok=True)
        if not self.settings_file.is_file():
            self.settings_file.write_text(DEFAULT_SETTINGS, encoding="utf-8")

    def settings(self) -> dict[str, Any]:
        self.make()
        with open(self.settings_file, "rb") as f:
            return tomllib.load(f)


def expand(p: str | Path) -> Path:
    return Path(os.path.expanduser(str(p)))


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_ts(value: Any) -> datetime | None:
    """ISO string, epoch seconds or epoch milliseconds -> aware UTC datetime."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        v = float(value)
        return datetime.fromtimestamp(v / 1000 if v > 1e11 else v, tz=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def read_jsonl(path: Path) -> Iterable[dict[str, Any]]:
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                yield obj


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, ensure_ascii=False, sort_keys=True, default=str) + "\n", encoding="utf-8")
    tmp.replace(path)


def read_json(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_table(df, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_json(path, orient="records", lines=True, force_ascii=False, date_format="iso")


def read_table(path: Path):
    import pandas as pd

    if not path.is_file() or path.stat().st_size == 0:
        return pd.DataFrame()
    return pd.read_json(path, lines=True, dtype=False, convert_dates=False)


ORACLE_ROLES = ("Interpreter", "Evaluator", "Decision-maker", "Ghost-writer")
NON_ORACLE_ROLES = ("Contextualizer", "Deliberator", "Strategist", "Editor")
UPTAKE = ("accept", "verify", "modify", "challenge", "confused", "unrelated")
