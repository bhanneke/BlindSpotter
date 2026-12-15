"""Regression tests for the bugs found in the 2026-12-13 code review."""

from __future__ import annotations

import http.client
import json
import re
import socket
import threading
import time
from pathlib import Path

import pandas as pd

import test_end_to_end as e2e
from blindspotter import backup, classify, cli, coder, judges, robust
from blindspotter.util import Workspace, read_table


def test_local_time_keeps_an_offset(tmp_path: Path) -> None:
    ws = e2e.setup(tmp_path)
    cli.main(["--dir", str(ws.root), "data"])
    p = read_table(ws.data / "prompts.jsonl")
    # before the fix, "local" produced naive UTC strings without an offset
    assert p["ts_local"].map(lambda s: bool(re.search(r"[+-]\d\d:\d\d$", s))).all()


def test_named_time_zone_moves_the_day(tmp_path: Path) -> None:
    ws = e2e.setup(tmp_path)
    s = ws.settings_file.read_text(encoding="utf-8").replace('timezone = "local"', 'timezone = "America/New_York"')
    ws.settings_file.write_text(s, encoding="utf-8")
    cli.main(["--dir", str(ws.root), "data"])
    p = read_table(ws.data / "prompts.jsonl")
    c = p[p["tool"] == "claude.ai"].iloc[0]  # typed 2026-10-01 09:00 UTC = 05:00 in New York
    assert c["day"] == "2026-10-01" and c["ts_local"].startswith("2026-10-01T05:00")


def test_empty_inputs_do_not_crash(tmp_path: Path) -> None:
    prompts = pd.DataFrame({"prompt_id": ["a"], "next_prompt_id": [None], "text": ["x"], "suggestion_accepted": [False]})
    assert classify.decision_points(prompts, pd.DataFrame({"prompt_id": ["a"]}), 2).empty
    assert classify.reversal_items(prompts, pd.DataFrame({"prompt_id": ["a"]}), {}) == []
    ws = Workspace(tmp_path / "ws")
    ws.make()
    cfg = ws.settings()
    cfg["judge"]["backend"] = "fake"
    df = classify.Run(ws, cfg, go=True).judge("uptake", [])
    assert "coded" in df and len(df) == 0


def test_malformed_answers_are_uncoded_not_fatal() -> None:
    assert judges.check_roles({"label": ["Evaluator"], "attempts_to_reduce_aleatoric_uncertainty": 1,
                               "attempts_to_reduce_epistemic_uncertainty": 0}) is None
    assert judges.check_uptake({"uptake": {"x": 1}}) is None
    row = {"candidates": [{"id": "m1"}]}
    assert judges.check_reversal({"reversed_by": [["m1"], "m1"]}, row)["reversed_by"] == ["m1"]


def test_plan_before_data_prints_a_hint(tmp_path: Path, capsys) -> None:
    ws = Workspace(tmp_path / "ws")
    cli.main(["--dir", str(ws.root), "plan"])
    assert "run `blindspotter data` first" in capsys.readouterr().out


def test_pilot_after_full_run_keeps_the_full_labels(tmp_path: Path, rubrics_available) -> None:
    ws = e2e.setup(tmp_path)
    d = ["--dir", str(ws.root)]
    cli.main(d + ["data"])
    cli.main(d + ["classify", "--go", "--yes"])
    n = len(read_table(ws.data / "labels_roles_work.jsonl"))
    cli.main(d + ["classify", "--go", "--yes", "--limit", "2"])
    assert len(read_table(ws.data / "labels_roles_work.jsonl")) == n


def test_robustness_skips_a_judge_identical_to_the_main_run(tmp_path: Path, rubrics_available) -> None:
    ws = e2e.setup(tmp_path)
    d = ["--dir", str(ws.root)]
    cli.main(d + ["data"])
    cli.main(d + ["classify", "--go", "--yes"])
    cfg = ws.settings()
    cfg["robustness"] = {"seed": 1, "n_prompts": 20, "n_replies": 10, "n_uptake": 5,
                         "judges": [{"tag": "same", "backend": "fake"}, {"tag": "rerun", "fingerprint_suffix": "#r1"}]}
    plan = robust.run(ws, cfg, go=True)
    assert "skipped" in plan["same"] and "roles_work" in plan["rerun"]


def test_history_backup_keeps_lines_after_the_source_is_cleared(tmp_path: Path) -> None:
    ws = e2e.setup(tmp_path)
    cfg = ws.settings()
    backup.run(ws, cfg)
    src = Path(cfg["sources"]["claude_dir"]) / "history.jsonl"
    before = (ws.backup / "claude" / "history.jsonl").read_text(encoding="utf-8").splitlines()
    src.write_text(json.dumps({"display": "a new prompt", "timestamp": 1, "sessionId": "x"}) + "\n", encoding="utf-8")
    backup.run(ws, cfg)
    after = (ws.backup / "claude" / "history.jsonl").read_text(encoding="utf-8").splitlines()
    assert after[: len(before)] == before and after[-1].startswith('{"display": "a new prompt"')


def test_coding_page_refuses_foreign_hosts_and_untokened_requests(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "ws")
    ws.make()
    with socket.socket() as sk:  # a free port, so parallel runs never collide
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    threading.Thread(target=coder.serve, args=(ws, port), daemon=True).start()

    def status(path, headers=None, data=None):
        # http.client talks to the socket directly (urllib would apply macOS system proxy settings)
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("POST" if data else "GET", path, body=data, headers=headers or {})
        r = c.getresponse()
        body = r.read().decode()
        c.close()
        return r.status, body

    for _ in range(100):  # wait until the server accepts connections
        try:
            status("/")
            break
        except OSError:
            time.sleep(0.1)

    code, page = status("/")
    token = re.search(r'TOKEN="([^"]+)"', page).group(1)
    assert status("/items")[0] == 403                                            # no token
    assert status("/items", {"Host": "evil.example:18813", "X-BlindSpotter-Token": token})[0] == 403  # rebinding
    assert status("/items", {"X-BlindSpotter-Token": token})[0] == 200
    body = json.dumps({"file": "roles", "prompt_id": "x", "field": "your_role", "value": "Other"}).encode()
    assert status("/answer", {"Content-Type": "text/plain"}, body)[0] == 403     # cross-site form post


def test_backup_skips_purely_automated_sessions(tmp_path: Path) -> None:
    ws = e2e.setup(tmp_path)
    cfg = ws.settings()
    d = Path(cfg["sources"]["claude_dir"]) / "projects" / "-auto"
    d.mkdir(parents=True)
    sdk, typed = {"type": "user", "entrypoint": "sdk-cli"}, {"type": "user", "entrypoint": "cli"}
    mention = {"type": "user", "entrypoint": "sdk-cli", "text": json.dumps(typed)}  # only quotes the other marker
    for name, rows in {"auto": [sdk, sdk], "mention": [mention], "resumed": [sdk, typed], "unmarked": [{"type": "user"}],
                       "partly": [sdk, {"type": "user"}]}.items():
        (d / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    old = ws.backup / "claude" / "projects" / "-auto" / "earlier.jsonl"  # a copy made before this rule
    old.parent.mkdir(parents=True)
    old.write_text(json.dumps(sdk) + "\n", encoding="utf-8")
    stamp = backup.run(ws, cfg)
    assert {f.stem for f in old.parent.glob("*.jsonl")} == {"resumed", "unmarked", "partly", "earlier"}
    assert stamp["automated_skipped"] >= 2
