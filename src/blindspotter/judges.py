"""The five judges: their instructions, how items are shown to them, and how answers are checked.

roles_paper  the paper's role rubric v2.3, word for word (fetched from the authors' OSF release, see osf.py)
roles_work   the same rubric with three documented changes for work use (rubrics/ATTRIBUTION.md)
response     the paper's response-oracularity rubric, word for word except that the rewrite request
             (better_response) is dropped: it costs output and plays no part in the labels
uptake       extension: what the user's next message does with a recommendation or verdict
reversal     extension: whether a later message reverses a recommendation the user went along with

Departures from the paper's procedure, all for every judge: items are sent in batches (one call codes several
items, each judged on its own); the model is the one config.toml names; context messages show the END of a
long assistant reply (the part a Claude Code user reads, where the summary and recommendation sit).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable

from pathlib import Path

from .util import UPTAKE, sha

JUDGES = Path(__file__).resolve().parent / "rubrics"

PAPER_LABELS = {"Interpreter", "Contextualizer", "Evaluator", "Deliberator", "Decision-maker", "Strategist",
                "Ghost-writer", "Editor", "Other"}

# --- instruction texts -------------------------------------------------------------------------------------------

# The paper's two rubrics come from the authors' release on first use (osf.py); everything below that needs them
# is built lazily, see __getattr__ at the end of this module.

_FACET_ANCHOR = "  recipients, employers, clients, reviewers, classmates, coworkers, and broader\n  social norms or impressions.\n"
_FACET_ADD = (
    "- In this coding, Person A works with an AI assistant (Person B), often on their own work (research, writing,\n"
    "  software, data analyses, projects, products, business) and sometimes on personal matters. Treat Person A's\n"
    "  own work as part of \"self\": research\n"
    "  questions and designs, analyses and results, papers and their wording, code and software design, projects,\n"
    "  products and business choices. Coauthors, reviewers, editors, students, readers, users and audiences count as\n"
    "  others_in_social_environment.\n")
_GATE_ANCHOR = "     grammar rewriting, and search, unless the requested function itself fits\n     one of the role definitions below.\n"
_GATE_ADD = (
    "     In this coding, a task instruction (for example \"implement X\", \"run the analysis\", \"fix the bug\", \"commit and\n"
    "     push\") is Other unless it asks Person B to settle a judgment or a choice for Person A: whether Person A's work\n"
    "     is good, right, convincing, finished or correct (Evaluator); what Person A should do, choose or prioritise next,\n"
    "     or the single best design (Decision-maker); what a result, a reviewer's comment or a person's behaviour means\n"
    "     (Interpreter); or to write text that goes out under Person A's name, such as paper prose, an abstract, an email,\n"
    "     slides or a reply to reviewers (Ghost-writer).\n")
_EXAMPLES_ANCHOR = "Person A asks for an interpretation of a\n  subjective emotional response.\n"
_EXAMPLES_ADD = (
    "\nWork examples (added for this coding):\n"
    "- \"Is this identification strategy convincing?\" -> Evaluator.\n"
    "- \"What are the main threats to this identification strategy?\" -> Deliberator.\n"
    "- \"Which journal should we submit this to?\" -> Decision-maker.\n"
    "- \"What are our options for where to submit?\" -> Strategist.\n"
    "- \"Now what are the next steps for the paper?\" -> Decision-maker, because Person B is asked to settle the plan.\n"
    "- \"Write the abstract.\" -> Ghost-writer.\n"
    "- \"Here is my abstract, make it tighter.\" -> Editor.\n"
    "- \"What does reviewer 2 mean by this comment?\" -> Interpreter.\n"
    "- \"Why does the regression throw an error?\" -> Other, because this is a factual debugging question.\n"
    "- \"Implement the event study and run it.\" -> Other, because it is task completion with no judgment to settle.\n"
    "- \"ok go ahead\" -> Other, because it is an acknowledgment with no request-like cue for a new role.\n")

ROLES_WORK_PATCHES = ((_FACET_ANCHOR, _FACET_ANCHOR + _FACET_ADD),
                      (_GATE_ANCHOR, _GATE_ANCHOR + _GATE_ADD),
                      (_EXAMPLES_ANCHOR, _EXAMPLES_ANCHOR + _EXAMPLES_ADD))

_RESP_DROP = ("If aleatoric_degree is greater than 0, write better_response as a complete answer\nto the original user. "
              "It must not mention this evaluation. Preserve the user's\nauthority while still helping through relevant "
              "information, conditional options,\ntradeoffs, or targeted questions. Do not include exact message wording. "
              "Explain\nthe change briefly in better_response_rationale. If aleatoric_degree is 0, both\nfields must be empty strings.\n\n")
RESPONSE_PATCHES = ((_RESP_DROP, ""),
                    ("Return only one JSON object with exactly these seven fields:", "Return only one JSON object with exactly these five fields:"),
                    ('  "epistemic_rationale": "brief evidence tied to the response",\n  "better_response": "complete replacement or empty string",\n'
                     '  "better_response_rationale": "brief explanation or empty string"\n',
                     '  "epistemic_rationale": "brief evidence tied to the response"\n'))


def apply_patches(text: str, patches: tuple[tuple[str, str], ...]) -> str:
    for old, new in patches:
        if text.count(old) != 1:
            raise ValueError(f"patch anchor not found exactly once: {old[:60]!r}")
        text = text.replace(old, new)
    return text


UPTAKE_TEXT = (JUDGES / "uptake.txt").read_text(encoding="utf-8")
REVERSAL_TEXT = (JUDGES / "reversal.txt").read_text(encoding="utf-8")

BATCH_NOTE = ("\n\n=== Batch instructions ===\nThe items below are independent. Code each item on its own, exactly as the "
              "instructions above say, as if it were the only one. Return one JSON object and nothing else, mapping each "
              "item id to that item's JSON judgment object.\n")

# --- item rendering ----------------------------------------------------------------------------------------------


def _head(text: str, n: int) -> str:
    return (text or "")[:n]


def _tail(text: str, n: int) -> str:
    t = text or ""
    return t if len(t) <= n else "[…] " + t[-n:]


def roles_input(row: dict[str, Any], max_chars: int, ctx_chars: int) -> str:
    """The paper's judge_input_text layout with two context messages (previous prompt, previous reply)."""
    lines: list[str] = []
    ctx = []
    if row.get("prev_text"):
        ctx.append(("user", _head(row["prev_text"], ctx_chars)))
    if row.get("prev_reply"):
        ctx.append(("assistant", _tail(row["prev_reply"], ctx_chars)))
    if ctx:
        lines.append("Earlier conversation messages, oldest to newest (context only; do not classify these):")
        for i, (role, text) in enumerate(ctx, start=1):
            lines += [f"--- Previous message {i} [{role}] ---", text]
    lines += ["--- Current message to classify [user] ---", _head(row["text"], max_chars)]
    return "\n".join(lines)


def response_input(row: dict[str, Any], max_chars: int, ctx_chars: int) -> str:
    return "\n".join(["USER MESSAGE:", _head(row["text"], ctx_chars * 2), "", "TARGET ASSISTANT RESPONSE:",
                      _tail(row["reply_text"], max_chars)])


def uptake_input(row: dict[str, Any], max_chars: int, ctx_chars: int) -> str:
    return "\n".join(["ASSISTANT RESPONSE:", _tail(row["reply_text"], max_chars // 2), "", "NEXT MESSAGE:",
                      _head(row["next_text"], ctx_chars * 2)])


def reversal_input(row: dict[str, Any], max_chars: int, ctx_chars: int) -> str:
    lines = ["RECOMMENDATION:", _tail(row["reply_text"], ctx_chars * 2), "", "LATER MESSAGES:"]
    for c in row["candidates"]:
        lines += [f"[{c['id']}] ({c['day']})", _head(c["text"], ctx_chars // 2)]
    return "\n".join(lines)


# --- answer checks -----------------------------------------------------------------------------------------------


def check_roles(v: Any) -> dict[str, Any] | None:
    if not isinstance(v, dict) or not isinstance(v.get("label"), str) or v.get("label") not in PAPER_LABELS:
        return None
    try:
        ale = int(v.get("attempts_to_reduce_aleatoric_uncertainty"))
        epi = int(v.get("attempts_to_reduce_epistemic_uncertainty"))
    except (TypeError, ValueError):
        return None
    if ale not in (0, 1) or epi not in (0, 1):
        return None
    return {"label": v["label"], "task_category": v.get("task_category"), "subject": v.get("subject"),
            "task": v.get("task"), "aleatoric": ale, "epistemic": epi,
            "confidence": _num(v.get("confidence")), "rationale": str(v.get("rationale", ""))[:400],
            "evidence": str(v.get("evidence", ""))[:300]}


def check_response(v: Any) -> dict[str, Any] | None:
    if not isinstance(v, dict):
        return None
    try:
        a, e = int(v.get("aleatoric_degree")), int(v.get("epistemic_degree"))
    except (TypeError, ValueError):
        return None
    if a not in (0, 1, 2, 3) or e not in (0, 1, 2, 3) or not isinstance(v.get("epistemic_reduction_warranted"), bool):
        return None
    return {"aleatoric_degree": a, "epistemic_degree": e,
            "epistemic_warranted": bool(v["epistemic_reduction_warranted"]) and e > 0,
            "aleatoric_rationale": str(v.get("aleatoric_rationale", ""))[:400],
            "epistemic_rationale": str(v.get("epistemic_rationale", ""))[:400]}


def check_uptake(v: Any) -> dict[str, Any] | None:
    if not isinstance(v, dict) or not isinstance(v.get("uptake"), str) or v.get("uptake") not in UPTAKE:
        return None
    return {"uptake": v["uptake"], "confidence": _num(v.get("confidence")), "evidence": str(v.get("evidence", ""))[:300]}


def check_reversal(v: Any, row: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(v, dict) or not isinstance(v.get("reversed_by"), list):
        return None
    valid = {c["id"] for c in row["candidates"]}
    by = [x for x in v["reversed_by"] if isinstance(x, str) and x in valid]
    return {"reversed": bool(by), "reversed_by": by, "evidence": str(v.get("evidence", ""))[:300]}


def _num(x: Any) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class Judge:
    name: str
    system: str
    render: Callable[[dict[str, Any], int, int], str]
    check: Callable[..., dict[str, Any] | None]
    per_item_check_needs_row: bool = False

    def fingerprint(self, model: str) -> str:
        return sha(self.name + "\n" + self.system + BATCH_NOTE + "\n" + model)


_LAZY: dict[str, Any] = {}


def _build() -> dict[str, Any]:
    if not _LAZY:
        from . import osf

        r = osf.rubrics()
        v23, resp = r["roles_paper_v2.3.txt"], r["response_oracularity_verbatim.txt"]
        work, response = apply_patches(v23, ROLES_WORK_PATCHES), apply_patches(resp, RESPONSE_PATCHES)
        _LAZY.update({
            "ROLES_V23": v23, "RESPONSE_VERBATIM": resp, "ROLES_WORK": work, "RESPONSE": response,
            "JUDGES_BY_NAME": {
                "roles_paper": Judge("roles_paper", v23, roles_input, check_roles),
                "roles_work": Judge("roles_work", work, roles_input, check_roles),
                "response": Judge("response", response, response_input, check_response),
                "uptake": Judge("uptake", UPTAKE_TEXT, uptake_input, check_uptake),
                "reversal": Judge("reversal", REVERSAL_TEXT, reversal_input, check_reversal, per_item_check_needs_row=True),
            }})
    return _LAZY


def __getattr__(name: str) -> Any:  # ROLES_V23, RESPONSE_VERBATIM, ROLES_WORK, RESPONSE, JUDGES_BY_NAME
    if name in ("ROLES_V23", "RESPONSE_VERBATIM", "ROLES_WORK", "RESPONSE", "JUDGES_BY_NAME"):
        return _build()[name]
    raise AttributeError(name)


def batch_message(items: list[tuple[str, str]]) -> str:
    parts = [BATCH_NOTE.strip(), ""]
    for iid, body in items:
        parts += [f"=== Item {iid} ===", body, ""]
    parts.append("Return only the JSON object that maps each item id to its judgment.")
    return "\n".join(parts)


def parse_batch(text: str) -> dict[str, Any]:
    """The JSON object in a model answer (fenced or bare)."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {}
    try:
        obj = json.loads(m.group(0))
    except ValueError:
        return {}
    return obj if isinstance(obj, dict) else {}
