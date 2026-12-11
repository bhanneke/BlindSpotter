"""Readers for the places AI conversations are kept. Each yields one record per prompt the user typed:

  tool, session, ts (UTC datetime), cwd, text, prompt_source, reply_text, reply_model

- Claude Code: ~/.claude/projects/<project>/<session>.jsonl (main sessions; subagents are skipped) and
  ~/.claude/history.jsonl, which keeps typed prompts of sessions whose transcripts were cleaned up.
- Codex: ~/.codex/sessions/**/*.jsonl rollouts (CLI and desktop app).
- Chat exports: ChatGPT and claude.ai data exports (.zip or conversations*.json), dropped into the workspace's
  exports folder. ChatGPT keeps every regenerated branch; only the branch the user last saw is read.

Every left-out entry is counted by reason, so the data report shows what was dropped and why.
"""

from __future__ import annotations

import json
import re
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any, Iterator

from .util import parse_ts, read_jsonl

REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
PASTE = re.compile(r"\[Pasted text #(\d+)[^\]]*\]")
TAG_ONLY = re.compile(r"^\s*<([a-zA-Z_][\w-]*)[^>]*>")
# Text Codex inserts as a user message: a ChatGPT conversation handed over to Codex.
CODEX_INJECTED = ("## Referenced ChatGPT conversation",)


def _content_text(content: Any) -> tuple[str, bool]:
    if isinstance(content, str):
        return content, False
    if isinstance(content, list):
        parts, tool = [], False
        for b in content:
            if not isinstance(b, dict):
                continue
            t = b.get("type")
            if t == "tool_result":
                tool = True
            elif t in ("text", "input_text", "output_text"):
                parts.append(b.get("text", ""))
            elif t in ("image", "input_image"):
                parts.append("[image]")
        return "\n".join(parts), tool
    return "", False


# --- Claude Code ------------------------------------------------------------------------------------------------

def _cc_skip(e: dict[str, Any], text: str) -> str | None:
    if e.get("entrypoint") == "sdk-cli":
        return "automated_sdk"
    if e.get("isMeta"):
        return "meta"
    if e.get("isCompactSummary"):
        return "compact_summary"
    origin = e.get("origin")
    if isinstance(origin, dict) and origin.get("kind") in ("task-notification", "peer"):
        return "not_typed"
    if e.get("turnOrigin") in ("sdk", "task_notification", "peer", "scheduled", "system") or \
            e.get("promptSource") in ("system", "sdk"):
        return "not_typed"
    t = text.lstrip()
    if not t:
        return "empty"
    if t.startswith(("<command-name>", "<command-message>", "<command-args>")):
        return "slash_command"
    if t.startswith("<local-command"):
        return "command_output"
    if t.startswith(("<bash-input>", "<bash-stdout>", "<bash-stderr>")):
        return "shell"
    if t.startswith("<task-notification>"):
        return "not_typed"
    if t.startswith("Caveat: The messages below"):
        return "meta"
    if t.startswith("[Request interrupted"):
        return "interrupt"
    return None


def claude_code_transcript(path: Path, reasons: Counter) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for e in read_jsonl(path):
        if e.get("isSidechain"):
            continue
        if e.get("type") == "user":
            text, tool = _content_text((e.get("message") or {}).get("content"))
            if tool:
                continue
            text = REMINDER.sub("", text).strip()
            why = _cc_skip(e, text)
            if why:
                reasons[f"claude_code:{why}"] += 1
                continue
            cur = {"tool": "claude-code", "uid": e.get("uuid"), "session": e.get("sessionId") or path.stem,
                   "ts": parse_ts(e.get("timestamp")), "cwd": e.get("cwd"), "text": text,
                   "prompt_source": e.get("promptSource") or "unknown", "_reply": [], "_models": Counter()}
            out.append(cur)
        elif e.get("type") == "assistant" and cur is not None:
            msg = e.get("message") or {}
            if msg.get("model") and msg["model"] != "<synthetic>":
                cur["_models"][msg["model"]] += 1
            for b in msg.get("content") or []:
                if isinstance(b, dict) and b.get("type") == "text" and b.get("text", "").strip():
                    cur["_reply"].append(b["text"].strip())
    return out


def claude_code(claude_dirs: list[Path], reasons: Counter) -> Iterator[dict[str, Any]]:
    """Transcripts from every given ~/.claude-like folder (live + backups), then history for sessions without one."""
    seen: set[str] = set()
    sessions: set[str] = set()
    for d in claude_dirs:
        for f in sorted((d / "projects").glob("*/*.jsonl")):
            sessions.add(f.stem)
            for p in claude_code_transcript(f, reasons):
                sessions.add(p["session"])
                key = p["uid"] or f"{p['session']}|{p['ts']}|{p['text'][:200]}"
                if key in seen:
                    reasons["claude_code:duplicate"] += 1
                    continue
                seen.add(key)
                yield _finish(p)
    hseen: set[tuple] = set()
    for d in claude_dirs:
        h = d / "history.jsonl"
        if not h.is_file():
            continue
        for r in read_jsonl(h):
            sid = r.get("sessionId")
            if not sid or sid in sessions:
                continue
            text = _expand_pastes(r.get("display", ""), r.get("pastedContents")).strip()
            key = (sid, r.get("timestamp"), text[:200])
            if key in hseen:
                reasons["claude_code_history:duplicate"] += 1
                continue
            hseen.add(key)
            if not text:
                reasons["claude_code_history:empty"] += 1
            elif text.startswith("/"):
                reasons["claude_code_history:slash_command"] += 1
            elif text.startswith("!"):
                reasons["claude_code_history:shell"] += 1
            else:
                yield {"tool": "claude-code", "session": sid, "ts": parse_ts(r.get("timestamp")), "cwd": r.get("project"),
                       "text": text, "prompt_source": "history", "reply_text": "", "reply_model": None,
                       "has_transcript": False}


def _expand_pastes(display: str, pasted: Any) -> str:
    if not isinstance(pasted, dict):
        return display

    def sub(m: re.Match) -> str:
        item = pasted.get(m.group(1))
        return item.get("content", m.group(0)) if isinstance(item, dict) else m.group(0)

    return PASTE.sub(sub, display)


def _finish(p: dict[str, Any]) -> dict[str, Any]:
    models = p.pop("_models", Counter())
    reply = p.pop("_reply", [])
    p.pop("uid", None)
    p["reply_text"] = "\n\n".join(reply)
    p["reply_model"] = models.most_common(1)[0][0] if models else None
    p["has_transcript"] = True
    return p


# --- Codex ------------------------------------------------------------------------------------------------------

def codex_rollout(path: Path, reasons: Counter) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    session, cwd, model, originator, automated = path.stem, None, None, None, False
    for e in read_jsonl(path):
        typ, pl = e.get("type"), e.get("payload") or {}
        if typ == "session_meta":
            session = pl.get("id") or pl.get("session_id") or session
            cwd = pl.get("cwd") or cwd
            originator = pl.get("originator")
            # sub-agent threads (e.g. the "guardian" auto-review) replay the agent's history as user messages
            automated = "subagent" in str(pl.get("source", "")) or pl.get("thread_source") in ("guardian_review",)
        elif typ == "turn_context":
            model = pl.get("model") or model
            cwd = pl.get("cwd") or cwd
        elif typ == "response_item" and pl.get("type") == "message":
            text, _ = _content_text(pl.get("content"))
            text = text.strip()
            if pl.get("role") == "user":
                if not text:
                    reasons["codex:empty"] += 1
                    continue
                if automated:
                    reasons["codex:subagent_session"] += 1
                    continue
                if TAG_ONLY.match(text) or text.startswith(CODEX_INJECTED):
                    reasons["codex:injected_context"] += 1
                    continue
                if originator and "exec" in str(originator).lower():
                    reasons["codex:automated_exec"] += 1
                    continue
                cur = {"tool": "codex", "session": session, "ts": parse_ts(e.get("timestamp")), "cwd": cwd, "text": text,
                       "prompt_source": "typed", "_reply": [], "_models": Counter()}
                out.append(cur)
            elif pl.get("role") == "assistant" and cur is not None and text:
                cur["_reply"].append(text)
                if model:
                    cur["_models"][model] += 1
    return [_finish(p) for p in out]


def codex(codex_dir: Path, reasons: Counter) -> Iterator[dict[str, Any]]:
    for f in sorted((codex_dir / "sessions").rglob("*.jsonl")):
        yield from codex_rollout(f, reasons)


# --- Chat exports -----------------------------------------------------------------------------------------------

def _export_files(folder: Path) -> Iterator[tuple[str, Any]]:
    """(name, parsed JSON) of every conversations*.json in the folder, inside zips too."""
    for f in sorted(folder.rglob("*")):
        if f.suffix.lower() == ".zip":
            with zipfile.ZipFile(f) as z:
                for n in sorted(z.namelist()):
                    if re.search(r"(^|/)conversations(-\d+)?\.json$", n, re.I):
                        yield f"{f.name}:{n}", json.loads(z.read(n))
        elif re.match(r"conversations(-\d+)?\.json$", f.name, re.I):
            yield str(f), json.loads(f.read_text(encoding="utf-8"))


def _chatgpt_branch(conv: dict[str, Any]) -> list[dict[str, Any]]:
    mapping = conv.get("mapping") or {}
    node = conv.get("current_node")
    chain = []
    while node and node in mapping:
        chain.append(mapping[node])
        node = mapping[node].get("parent")
    if not chain:  # no current_node: fall back to all nodes by time
        chain = sorted(mapping.values(), key=lambda n: ((n.get("message") or {}).get("create_time") or 0))
        return [n for n in chain if n.get("message")]
    return [n for n in reversed(chain) if n.get("message")]


def _chatgpt_text(content: Any) -> str:
    if not isinstance(content, dict):
        return ""
    parts = content.get("parts")
    if isinstance(parts, list):
        return "\n".join(p if isinstance(p, str) else (p.get("text", "") if isinstance(p, dict) else "") for p in parts).strip()
    return str(content.get("text") or "").strip()


def chat_exports(folder: Path, reasons: Counter) -> Iterator[dict[str, Any]]:
    seen: set[tuple] = set()
    for name, data in _export_files(folder):
        convs = data if isinstance(data, list) else next((v for v in data.values() if isinstance(v, list)), []) \
            if isinstance(data, dict) else []
        for conv in convs:
            if not isinstance(conv, dict):
                continue
            if "mapping" in conv:
                tool, sid = "chatgpt", conv.get("conversation_id") or conv.get("id")
                msgs = []
                for n in _chatgpt_branch(conv):
                    m = n["message"]
                    role = (m.get("author") or {}).get("role")
                    if role not in ("user", "assistant"):
                        continue
                    msgs.append((role, _chatgpt_text(m.get("content")), m.get("create_time"),
                                 (m.get("metadata") or {}).get("model_slug")))
            elif "chat_messages" in conv:
                tool, sid = "claude.ai", conv.get("uuid")
                msgs = []
                for m in conv.get("chat_messages") or []:
                    text = m.get("text") or _content_text(m.get("content"))[0]
                    msgs.append(("user" if m.get("sender") == "human" else "assistant", (text or "").strip(),
                                 m.get("created_at"), None))
            else:
                reasons["export:unknown_format"] += 1
                continue
            cur, prompts = None, []
            for role, text, ts, model in msgs:
                if role == "user":
                    if not text:
                        reasons[f"{tool}:empty"] += 1
                        cur = None
                        continue
                    key = (sid, str(ts), text[:200])
                    if key in seen:
                        reasons[f"{tool}:duplicate"] += 1
                        cur = None
                        continue
                    seen.add(key)
                    cur = {"tool": tool, "session": sid, "ts": parse_ts(ts), "cwd": None, "text": text,
                           "prompt_source": "typed", "_reply": [], "_models": Counter()}
                    prompts.append(cur)
                elif cur is not None and text:
                    cur["_reply"].append(text)
                    if model:
                        cur["_models"][model] += 1
            for p in prompts:
                yield _finish(p)
