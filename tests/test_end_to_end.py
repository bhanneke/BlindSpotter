"""Synthetic histories for every source, the fake judge, and the whole CLI from data to report."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from blindspotter import backup, cli, judges  # noqa: E402
from blindspotter.util import Workspace, read_json, read_table  # noqa: E402

TEXTS = ["is this identification convincing?", "ok go ahead", "what are our options?", "write the abstract",
         "that is wrong, revert it", "which journal should we pick?", "perfect", "implement it"]
DAYS = ["2026-07-10", "2026-08-10", "2026-09-10", "2026-10-10", "2026-11-10", "2026-12-01"]


def claude_code(home: Path) -> None:
    d = home / ".claude" / "projects" / "-Users-x-PaperA"
    d.mkdir(parents=True)
    for k, day in enumerate(DAYS):
        for s in range(3):
            sid, lines = f"cc{k}{s}", []
            for i, t in enumerate(TEXTS):
                ts = f"{day}T10:{i:02d}:00.000Z"
                lines += [{"type": "user", "uuid": f"{sid}u{i}", "sessionId": sid, "timestamp": ts, "cwd": "/Users/x/PaperA",
                           "promptSource": "suggestion_accepted" if i == 6 else "typed", "message": {"content": t}},
                          {"type": "assistant", "sessionId": sid, "message": {"model": ["m-old", "m-new"][k // 3],
                                                                             "content": [{"type": "text", "text": f"I recommend option {i}."}]}},
                          {"type": "user", "sessionId": sid, "message": {"content": [{"type": "tool_result", "content": "x"}]}}]
            lines += [{"type": "user", "sessionId": sid, "timestamp": f"{day}T11:00:00Z", "entrypoint": "sdk-cli",
                       "promptSource": "sdk", "message": {"content": "You are a pipeline"}},
                      {"type": "user", "sessionId": sid, "timestamp": f"{day}T11:01:00Z",
                       "message": {"content": "<command-name>/login</command-name>"}}]
            (d / f"{sid}.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    (home / ".claude" / "history.jsonl").write_text("\n".join(
        json.dumps({"display": t, "timestamp": 1777000000000 + i * 60000, "project": "/Users/x/Old", "sessionId": "lost"})
        for i, t in enumerate(TEXTS + ["/login"])) + "\n")


def codex(home: Path) -> None:
    d = home / ".codex" / "sessions" / "2026" / "11" / "01"
    d.mkdir(parents=True)
    lines = [{"timestamp": "2026-11-01T10:00:00Z", "type": "session_meta", "payload": {"id": "cx1", "cwd": "/Users/x/Teaching", "originator": "Codex Desktop"}},
             {"timestamp": "2026-11-01T10:00:01Z", "type": "turn_context", "payload": {"model": "gpt-x", "cwd": "/Users/x/Teaching"}},
             {"timestamp": "2026-11-01T10:00:02Z", "type": "response_item", "payload": {"type": "message", "role": "user",
              "content": [{"type": "input_text", "text": "<environment_context><cwd>/x</cwd></environment_context>"}]}}]
    for i, t in enumerate(TEXTS):
        lines += [{"timestamp": f"2026-11-01T10:{i + 1:02d}:00Z", "type": "response_item", "payload": {"type": "message", "role": "user",
                   "content": [{"type": "input_text", "text": t}]}},
                  {"timestamp": f"2026-11-01T10:{i + 1:02d}:30Z", "type": "response_item", "payload": {"type": "message", "role": "assistant",
                   "content": [{"type": "output_text", "text": "You should do B."}]}}]
    (d / "rollout-cx1.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    guardian = [{"timestamp": "2026-11-01T11:00:00Z", "type": "session_meta",
                 "payload": {"id": "cx2", "source": {"subagent": {"other": "guardian"}}, "thread_source": "guardian_review"}},
                {"timestamp": "2026-11-01T11:00:01Z", "type": "response_item", "payload": {"type": "message", "role": "user",
                 "content": [{"type": "input_text", "text": "The following is the Codex agent history"}]}}]
    (d / "rollout-cx2.jsonl").write_text("\n".join(json.dumps(x) for x in guardian) + "\n")


def exports(ws: Workspace) -> None:
    ws.exports.mkdir(parents=True, exist_ok=True)
    mapping, parent = {}, None
    for i, t in enumerate(TEXTS[:4]):
        for role, text in (("user", t), ("assistant", "Do B.")):
            nid = f"n{len(mapping)}"
            mapping[nid] = {"id": nid, "parent": parent, "message": {"author": {"role": role}, "create_time": 1780000000 + len(mapping),
                            "content": {"parts": [text]}, "metadata": {"model_slug": "gpt-chat"}}}
            parent = nid
    mapping["dead"] = {"id": "dead", "parent": "n0", "message": {"author": {"role": "assistant"}, "create_time": 1780000001,
                       "content": {"parts": ["regenerated, not shown"]}}}
    chatgpt = [{"conversation_id": "g1", "title": "t", "current_node": parent, "mapping": mapping}]
    with zipfile.ZipFile(ws.exports / "chatgpt-export.zip", "w") as z:
        z.writestr("conversations.json", json.dumps(chatgpt))
    claude_ai = [{"uuid": "c1", "chat_messages": [{"sender": "human", "text": "should I take the job?", "created_at": "2026-10-01T09:00:00Z"},
                                                   {"sender": "assistant", "text": "Yes, take it.", "created_at": "2026-10-01T09:00:10Z"}]}]
    (ws.exports / "claude-ai").mkdir()
    (ws.exports / "claude-ai" / "conversations.json").write_text(json.dumps(claude_ai))


def setup(tmp: Path) -> Workspace:
    home = tmp / "home"
    claude_code(home)
    codex(home)
    ws = Workspace(tmp / "ws")
    ws.make()
    s = ws.settings_file.read_text()
    s = s.replace('claude_dir = "~/.claude"', f"claude_dir = '{home.as_posix()}/.claude'").replace('codex_dir = "~/.codex"', f"codex_dir = '{home.as_posix()}/.codex'")
    s = s.replace('backend = "claude-cli"', 'backend = "fake"').replace("bootstrap = 2000", "bootstrap = 200")
    s = s.replace("min_prompts_per_model = 100", "min_prompts_per_model = 5")
    ws.settings_file.write_text(s)
    exports(ws)
    return ws


def test_everything(tmp_path: Path, rubrics_available) -> None:
    ws = setup(tmp_path)
    d = ["--dir", str(ws.root)]
    cli.main(d + ["predict", "--answers", "50-75,rose,50-70,Evaluator"])
    cli.main(d + ["data"])
    rep = read_json(ws.data / "data_report.json")
    assert rep["by_tool"] == {"claude-code": 18 * 8 + 8, "codex": 8, "chatgpt": 4, "claude.ai": 1}
    assert rep["left_out"]["claude_code:automated_sdk"] == 18 and rep["left_out"]["codex:injected_context"] == 1
    assert rep["left_out"]["codex:subagent_session"] == 1
    p = read_table(ws.data / "prompts.jsonl")
    assert "regenerated, not shown" not in " ".join(p["reply_text"])  # only the branch the user saw

    cli.main(d + ["classify"])  # plan only
    assert not (ws.data / "labels_roles_work.jsonl").exists()
    cli.main(d + ["classify", "--go", "--yes"])
    for j in ("roles_work", "response", "uptake", "reversal"):
        assert (ws.data / f"labels_{j}.jsonl").is_file(), j
    cli.main(d + ["report"])
    A = read_json(ws.reports / "analysis.json")
    assert A["roles"]["coded"] == rep["prompts"] and "months" in A["roles"]["drift"]["requests_lpm"]
    assert A["uptake"]["decision_points"] > 0 and "reversal" in A
    html = (ws.reports / "report.html").read_text()
    assert "Your guesses against the data" in html and "<table" in html and "<svg" in html
    assert "Technical appendix" in html and "Identification and estimation" in html and "e2er" not in html.lower()
    assert "Experimental prototype, version 0.1" in html and "Experimental prototype, version 0.1" in (ws.reports / "report.md").read_text(encoding="utf-8")

    n = len(ws.ledger.read_text().splitlines())
    cli.main(d + ["check", "--go", "--yes"])  # nothing new: everything from the cache
    assert len(ws.ledger.read_text().splitlines()) == n

    # robustness with two stand-in judges, one a replicate with its own cache keys
    st = ws.settings_file.read_text()
    st = st.replace('{ tag = "rerun", seed = 7, fingerprint_suffix = "#replicate-1" }   # the main model again, other batches',
                    '{ tag = "rerun", backend = "fake", seed = 7, fingerprint_suffix = "#replicate-1" }')
    st = st.replace('{ tag = "sonnet", backend = "claude-cli", model = "sonnet" }', '{ tag = "other", backend = "fake" }')
    st = st.replace("n_prompts = 400", "n_prompts = 60").replace("n_replies = 200", "n_replies = 40").replace("n_uptake = 200", "n_uptake = 20")
    ws.settings_file.write_text(st)
    cli.main(d + ["robustness"])  # plan only
    assert not (ws.data / "robust" / "rerun").exists() or not any((ws.data / "robust" / "rerun").glob("labels_*"))
    cli.main(d + ["robustness", "--go", "--yes"])
    R = read_json(ws.reports / "robustness.json")
    assert set(R) == {"roles_work", "response", "uptake"} and R["roles_work"]["all"]["n"] > 0
    assert "Robustness of the coding" in (ws.reports / "report.md").read_text()
    assert len(ws.ledger.read_text().splitlines()) == n  # robustness calls go to their own logs


def test_backup_copies_and_never_deletes(tmp_path: Path) -> None:
    ws = setup(tmp_path)
    cfg = ws.settings()
    first = backup.run(ws, cfg)
    assert first["copied"] == 18 + 1 + 2
    src = Path(cfg["sources"]["claude_dir"]) / "projects" / "-Users-x-PaperA" / "cc00.jsonl"
    src.unlink()
    again = backup.run(ws, cfg)
    assert again["copied"] == 0 and (ws.backup / "claude" / "projects" / "-Users-x-PaperA" / "cc00.jsonl").is_file()
    f = backup.set_retention(cfg, 3650)
    assert json.loads(f.read_text())["cleanupPeriodDays"] == 3650


def test_rubrics_are_the_paper_plus_marked_changes(rubrics_available) -> None:
    rebuilt = judges.ROLES_WORK
    for old, new in judges.ROLES_WORK_PATCHES:
        rebuilt = rebuilt.replace(new, old)
    assert rebuilt == judges.ROLES_V23
    assert "better_response" not in judges.RESPONSE
    assert len(judges.RESPONSE_VERBATIM) - len(judges.RESPONSE) < 700
