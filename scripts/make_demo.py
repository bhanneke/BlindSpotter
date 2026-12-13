"""Build a synthetic demo workspace and report: invented Claude Code sessions over nine months, coded by the fake
judge. Nothing in it comes from a real person. Used for the example screenshot on the project page.

    python3 scripts/make_demo.py [workspace folder]   -> prints the path of the demo report.html
"""

from __future__ import annotations

import json
import random
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from blindspotter import cli  # noqa: E402
from blindspotter.util import Workspace  # noqa: E402

OPENERS = ["is this {x} convincing?", "which {x} should we use?", "write the {x} for me", "what are the options for the {x}?",
           "here is my draft of the {x}, tighten it", "why did the {x} fail?", "ok go ahead", "what does the reviewer mean about the {x}?",
           "implement the {x}", "that {x} is wrong, revert it", "what should I do next with the {x}?", "list considerations for the {x}",
           "perfect, commit it", "can you check the {x} against the data?", "draft an email about the {x}", "is the {x} good enough to submit?"]
THINGS = ["abstract", "identification strategy", "event study", "figure", "intro", "data pipeline", "venue", "robustness table",
          "slides", "cover letter", "regression", "dashboard", "test suite", "budget", "timeline", "survey design"]
PROJECTS = ["PaperA", "PaperB", "Teaching", "SideProject"]


def build(root: Path) -> Path:
    rng = random.Random(7)
    home = root / "home"
    d = home / ".claude" / "projects"
    start = date(2026, 4, 1)
    n = 0
    for s in range(120):
        day = start + timedelta(days=rng.randrange(0, 250))
        model = "model-a" if day < date(2026, 8, 15) else "model-b"
        proj = rng.choice(PROJECTS)
        folder = d / f"-demo-{proj}"
        folder.mkdir(parents=True, exist_ok=True)
        lines = []
        for i in range(rng.randrange(6, 22)):
            text = rng.choice(OPENERS).format(x=rng.choice(THINGS)) + rng.choice(["", " please", " now", " quickly", " again"])
            ts = f"{day.isoformat()}T{9 + i // 6:02d}:{(i * 7) % 60:02d}:00Z"
            lines += [{"type": "user", "uuid": f"s{s}u{i}", "sessionId": f"s{s}", "timestamp": ts, "cwd": f"/demo/{proj}",
                       "promptSource": "suggestion_accepted" if rng.random() < 0.04 else "typed", "message": {"content": text}},
                      {"type": "assistant", "sessionId": f"s{s}", "message": {"model": model, "content": [
                          {"type": "text", "text": rng.choice(["I recommend the second option.", "Done. The tests pass.",
                                                               "You should submit it as it is.", "Here are three options to choose from."])}]}}]
            n += 1
        (folder / f"s{s}.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    ws = Workspace(root / "ws")
    ws.make()
    s = ws.settings_file.read_text()
    s = s.replace('claude_dir = "~/.claude"', f"claude_dir = '{home.as_posix()}/.claude'").replace("codex = true", "codex = false")
    s = s.replace('backend = "claude-cli"', 'backend = "fake"').replace("min_prompts_per_model = 100", "min_prompts_per_model = 20")
    ws.settings_file.write_text(s)
    a = ["--dir", str(ws.root)]
    cli.main(a + ["predict", "--answers", "25-50,rose,50-70,Evaluator"])
    for step in (["data"], ["classify", "--go", "--yes"], ["report"]):
        cli.main(a + step)
    return ws.reports / "report.html"


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp())
    print(build(out))
