"""Stage 1: collect the user's prompts from every enabled source into data/prompts.jsonl."""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from . import sources
from .util import Workspace, expand, sha, write_json, write_table

APPROVAL = re.compile(r"^\W*(ok|okay|good|great|perfect|nice|yes|yep|sure|go ahead|do it|thanks?|cool|looks good|"
                      r"go on|continue|proceed)\b", re.I)


def project_of(cwd: Any, tool: str) -> str:
    if not cwd or not isinstance(cwd, str):
        return tool
    p = Path(cwd)
    if p == Path.home():
        return "home"
    return p.name or "home"


def collect(ws: Workspace, cfg: dict[str, Any]) -> tuple[pd.DataFrame, dict[str, Any]]:
    s = cfg["sources"]
    reasons: Counter = Counter()
    rows: list[dict[str, Any]] = []
    if s.get("claude_code", True):
        dirs = [expand(s.get("claude_dir", "~/.claude"))]
        if (ws.backup / "claude").is_dir():
            dirs.append(ws.backup / "claude")
        rows += list(sources.claude_code([d for d in dirs if d.is_dir()], reasons))
    if s.get("codex", True):
        dirs = [expand(s.get("codex_dir", "~/.codex"))]
        if (ws.backup / "codex").is_dir():
            dirs.append(ws.backup / "codex")
        seen = set()
        for d in dirs:
            if (d / "sessions").is_dir():
                for r in sources.codex(d, reasons):
                    k = (r["session"], str(r["ts"]), r["text"][:200])
                    if k in seen:
                        reasons["codex:duplicate"] += 1
                        continue
                    seen.add(k)
                    rows.append(r)
    if s.get("exports", True) and ws.exports.is_dir():
        rows += list(sources.chat_exports(ws.exports, reasons))

    if not rows:
        return pd.DataFrame(), {"prompts": 0, "left_out": dict(reasons)}
    df = pd.DataFrame(rows)
    df = df[df["ts"].notna()].copy()
    excl = [x for x in s.get("exclude_paths", []) if x]
    if excl:
        m = df["cwd"].fillna("").map(lambda c: any(x in c for x in excl))
        reasons["excluded_path"] += int(m.sum())
        df = df[~m]

    w = cfg.get("window", {})
    tzname = w.get("timezone") or "local"
    # pandas Timestamp.astimezone(None) gives naive UTC, so resolve the local zone explicitly
    tz = datetime.now().astimezone().tzinfo if tzname == "local" else ZoneInfo(tzname)
    df["ts_local"] = df["ts"].map(lambda t: pd.Timestamp(t).tz_convert(tz).to_pydatetime())
    df["day"] = df["ts_local"].map(lambda t: t.date())
    n0 = len(df)
    if w.get("start"):
        df = df[df["day"] >= date.fromisoformat(w["start"])]
    if w.get("end"):
        df = df[df["day"] <= date.fromisoformat(w["end"])]
    reasons["outside_window"] += n0 - len(df)
    if df.empty:
        return df, {"prompts": 0, "left_out": dict(reasons)}

    start = df["day"].min()
    df = df.sort_values(["tool", "session", "ts"]).reset_index(drop=True)
    df["prompt_id"] = [sha(f"{a}|{b}|{t.isoformat()}|{x}")[:16] for a, b, t, x in zip(df["tool"], df["session"], df["ts"], df["text"])]
    g = df.groupby(["tool", "session"])
    df["prev_text"] = g["text"].shift(1).fillna("")
    df["prev_reply"] = g["reply_text"].shift(1).fillna("")
    df["next_prompt_id"] = g["prompt_id"].shift(-1)
    df["project"] = [project_of(c, t) for c, t in zip(df["cwd"], df["tool"])]
    df["month"] = df["ts_local"].map(lambda t: t.strftime("%Y-%m"))
    df["days"] = df["day"].map(lambda d: (d - start).days)
    df["n_words"] = df["text"].map(lambda x: len(x.split()))
    df["short_approval"] = df["text"].map(lambda x: bool(APPROVAL.match(x)) and len(x.split()) <= 6)
    df["suggestion_accepted"] = df["prompt_source"].eq("suggestion_accepted")
    df["has_reply"] = df["reply_text"].fillna("").str.len() > 0
    df["session"] = df["tool"] + ":" + df["session"].astype(str)
    df = df.sort_values("ts").reset_index(drop=True)
    for c in ("ts", "ts_local"):
        df[c] = df[c].map(lambda t: t.isoformat())
    df["day"] = df["day"].map(str)
    df = df.drop(columns=[c for c in ("has_transcript",) if c in df])

    report = {"prompts": int(len(df)), "sessions": int(df["session"].nunique()),
              "first_day": str(df["day"].min()), "last_day": str(df["day"].max()),
              "by_tool": {k: int(v) for k, v in df["tool"].value_counts().items()},
              "with_reply": int(df["has_reply"].sum()),
              "by_month": {k: int(v) for k, v in df["month"].value_counts().sort_index().items()},
              "by_month_with_reply": {k: int(v) for k, v in df[df["has_reply"]]["month"].value_counts().sort_index().items()},
              "models": {k: int(v) for k, v in df["reply_model"].value_counts().items()},
              "left_out": dict(sorted(reasons.items()))}
    return df, report


def build(ws: Workspace, cfg: dict[str, Any]) -> tuple[pd.DataFrame, dict[str, Any]]:
    ws.make()
    df, report = collect(ws, cfg)
    write_table(df, ws.data / "prompts.jsonl")
    write_json(ws.data / "data_report.json", report)
    return df, report
