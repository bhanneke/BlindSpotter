"""Predictions first: four guesses about your own use, recorded before you see any number.

People in the paper this tool follows under-reported how often they used the model as an oracle. Recording your
guesses first lets the report show how far your picture of yourself is off.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .util import Workspace, read_json, sha, write_json

QUESTIONS = [
    ("oracle_share", "When you ask an AI for help with a judgment, what share of those requests ask it to SUPPLY the "
     "judgment (interpret, evaluate, decide, or write it for you) rather than give you material to judge yourself?",
     [("<25", "under 25%", (0.0, 0.25)), ("25-50", "25-50%", (0.25, 0.5)), ("50-75", "50-75%", (0.5, 0.75)),
      (">75", "over 75%", (0.75, 1.0))]),
    ("trend", "Over the period your history covers, how has that share changed?",
     [("rose", "it rose", None), ("flat", "roughly flat", None), ("fell", "it fell", None)]),
    ("acceptance", "When the AI recommended something (a choice, a next step, a verdict), in what share of cases did you "
     "go along without checking, changing or challenging it?",
     [("<30", "under 30%", (0.0, 0.3)), ("30-50", "30-50%", (0.3, 0.5)), ("50-70", "50-70%", (0.5, 0.7)),
      (">70", "over 70%", (0.7, 1.0))]),
    ("top_role", "When you do hand over the judgment, which kind is most frequent?",
     [("Interpreter", "Interpreter: what does this mean / why did they do that?", None),
      ("Evaluator", "Evaluator: is this good / right / convincing?", None),
      ("Decision-maker", "Decision-maker: what should I do / which one?", None),
      ("Ghost-writer", "Ghost-writer: write it for me", None)]),
]


def ask(ws: Workspace, answers: list[str] | None = None) -> dict[str, Any]:
    """Ask on the terminal (or take answers given in order) and store them with the time."""
    rec: dict[str, Any] = {"recorded_at": datetime.now().astimezone().isoformat(timespec="seconds"), "answers": {}}
    for i, (key, q, opts) in enumerate(QUESTIONS):
        if answers is not None:
            choice = answers[i]
        else:
            print(f"\n{i + 1}. {q}")
            for k, (code, label, _) in enumerate(opts, start=1):
                print(f"   {k}) {label}")
            while True:
                raw = input("   your answer (number): ").strip()
                if raw.isdigit() and 1 <= int(raw) <= len(opts):
                    choice = opts[int(raw) - 1][0]
                    break
        if choice not in [o[0] for o in opts]:
            raise ValueError(f"{key}: {choice!r} is not one of {[o[0] for o in opts]}")
        rec["answers"][key] = choice
    if answers is None:
        rec["why"] = input("\nAnything you want to note about why (optional): ").strip()
    rec["fingerprint"] = sha(repr(sorted(rec["answers"].items())) + rec["recorded_at"])
    hist = read_json(ws.predictions, {"rounds": []})
    hist["rounds"].append(rec)
    write_json(ws.predictions, hist)
    return rec


def latest(ws: Workspace) -> dict[str, Any] | None:
    h = read_json(ws.predictions)
    return h["rounds"][-1] if h and h.get("rounds") else None


def range_of(key: str, code: str):
    for k, _, opts in QUESTIONS:
        if k == key:
            for c, label, rng in opts:
                if c == code:
                    return label, rng
    return code, None
