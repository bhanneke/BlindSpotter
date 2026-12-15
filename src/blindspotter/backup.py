"""Keep the history drift detection needs.

Claude Code deletes session transcripts after `cleanupPeriodDays` (30 by default) and keeps only the typed prompts
in history.jsonl; without the transcripts there is no reply, no model name and no uptake. Codex keeps its sessions
until you delete them. ChatGPT and claude.ai keep history online, but only a data export brings it here.

  blindspotter backup status          what is kept where, and for how long
  blindspotter backup run             copy new and grown session files into <workspace>/backup (never deletes)
  blindspotter backup setup           raise Claude Code's retention and schedule a daily `backup run`
"""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from .util import Workspace, expand

LABEL = "io.blindspotter.backup"


def is_automated(f: Path) -> bool:
    """True if every user entry of a Claude Code session comes from an automated call (`claude -p`, the SDK); the
    analysis leaves those out. One user entry without that marker, or an unreadable line, keeps the session."""
    found = False
    with f.open(encoding="utf-8", errors="replace") as h:
        for line in h:
            if not line.strip():
                continue
            try:
                e = json.loads(line)
            except ValueError:
                return False
            if not isinstance(e, dict) or e.get("type") != "user":
                continue
            if e.get("entrypoint") != "sdk-cli":
                return False
            found = True
    return found


def _claude_settings(claude_dir: Path) -> tuple[Path, dict[str, Any]]:
    f = claude_dir / "settings.json"
    return f, (json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {})


def _pairs(ws: Workspace, cfg: dict[str, Any]) -> list[tuple[Path, Path, str]]:
    s = cfg["sources"]
    cd, xd = expand(s.get("claude_dir", "~/.claude")), expand(s.get("codex_dir", "~/.codex"))
    return [(cd / "projects", ws.backup / "claude" / "projects", "*/*.jsonl"),
            (cd, ws.backup / "claude", "history.jsonl"),
            (xd / "sessions", ws.backup / "codex" / "sessions", "**/*.jsonl")]


def run(ws: Workspace, cfg: dict[str, Any]) -> dict[str, int]:
    """Copy every session file that is new or has grown, except purely automated Claude Code sessions. A file that
    disappeared at the source stays in the backup, and so does every copy made earlier."""
    copied = kept = automated = 0
    for src, dst, pattern in _pairs(ws, cfg):
        if not src.is_dir():
            continue
        for f in src.glob(pattern):
            if not f.is_file():
                continue
            t = dst / f.relative_to(src)
            if f.name == "history.jsonl" and t.is_file():
                # the source may be cleared or rewritten: keep every line ever seen, add the new ones in order
                old = t.read_text(encoding="utf-8", errors="replace").splitlines()
                seen = set(old)
                new = [ln for ln in f.read_text(encoding="utf-8", errors="replace").splitlines() if ln and ln not in seen]
                if new:
                    tmp = t.with_suffix(t.suffix + ".part")
                    tmp.write_text("\n".join(old + new) + "\n", encoding="utf-8")
                    tmp.replace(t)
                    copied += 1
                else:
                    kept += 1
                continue
            if t.is_file() and t.stat().st_size >= f.stat().st_size:
                kept += 1
                continue
            if src.name == "projects" and is_automated(f):
                automated += 1
                continue
            t.parent.mkdir(parents=True, exist_ok=True)
            tmp = t.with_suffix(t.suffix + ".part")
            shutil.copy2(f, tmp)
            tmp.replace(t)
            copied += 1
    stamp = {"at": datetime.now().astimezone().isoformat(timespec="seconds"), "copied": copied, "unchanged": kept,
             "automated_skipped": automated}
    (ws.backup).mkdir(parents=True, exist_ok=True)
    (ws.backup / "last_run.json").write_text(json.dumps(stamp), encoding="utf-8")
    return stamp


def status(ws: Workspace, cfg: dict[str, Any]) -> list[str]:
    s = cfg["sources"]
    cd = expand(s.get("claude_dir", "~/.claude"))
    _, cs = _claude_settings(cd)
    days = cs.get("cleanupPeriodDays")
    out = [f"Claude Code keeps transcripts for {days if days is not None else 30} days"
           + (" (the default; older sessions are deleted)" if days is None else "") + "."]
    for src, dst, pattern in _pairs(ws, cfg):
        n_src = sum(1 for _ in src.glob(pattern)) if src.is_dir() else 0
        n_dst = sum(1 for _ in dst.glob(pattern)) if dst.is_dir() else 0
        out.append(f"{src}: {n_src} files; backup {dst}: {n_dst} files")
    last = ws.backup / "last_run.json"
    stamp = json.loads(last.read_text(encoding="utf-8")) if last.is_file() else {}
    out.append(f"Last backup run: {stamp['at']}" if stamp else "No backup run yet.")
    if stamp.get("automated_skipped"):
        out.append(f"Skipped {stamp['automated_skipped']:,} sessions with only automated calls (claude -p, SDK); the analysis leaves them out.")
    n_exp = sum(1 for f in ws.exports.rglob("*") if f.is_file()) if ws.exports.is_dir() else 0
    out.append(f"Chat exports in {ws.exports}: {n_exp} files. ChatGPT: Settings → Data controls → Export data; "
               f"claude.ai: Settings → Privacy → Export data. Put each export .zip there (monthly is enough).")
    return out


def set_retention(cfg: dict[str, Any], days: int) -> Path:
    """Set cleanupPeriodDays in ~/.claude/settings.json, keeping a copy of the old file next to it."""
    f, cs = _claude_settings(expand(cfg["sources"].get("claude_dir", "~/.claude")))
    if f.is_file():
        shutil.copy2(f, f.with_name(f"settings.json.bak-blindspotter-{datetime.now():%Y%m%d%H%M%S}"))
    cs["cleanupPeriodDays"] = days
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(cs, indent=2) + "\n", encoding="utf-8")
    return f


def schedule(ws: Workspace, hour: int = 12) -> list[str]:
    """Daily `blindspotter backup run`: a LaunchAgent on macOS, a Task Scheduler task on Windows, a crontab line elsewhere."""
    cmd = [sys.executable, "-m", "blindspotter", "--dir", str(ws.root), "backup", "run"]
    if platform.system() == "Darwin":
        plist = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        args = "".join(f"<string>{c}</string>" for c in cmd)
        plist.parent.mkdir(parents=True, exist_ok=True)
        plist.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>{LABEL}</string>
<key>ProgramArguments</key><array>{args}</array>
<key>StartCalendarInterval</key><dict><key>Hour</key><integer>{hour}</integer><key>Minute</key><integer>0</integer></dict>
<key>StandardOutPath</key><string>{ws.backup}/launchd.log</string>
<key>StandardErrorPath</key><string>{ws.backup}/launchd.log</string>
</dict></plist>
""")
        r = subprocess.run(["launchctl", "load", "-w", str(plist)], capture_output=True, text=True)
        return [f"wrote {plist}", "loaded" if r.returncode == 0 else f"launchctl: {r.stderr.strip()}",
                f"remove with: launchctl unload -w {plist} && rm {plist}"]
    if platform.system() == "Windows":
        task = "BlindSpotterBackup"
        tr = f'"{sys.executable}" -m blindspotter --dir "{ws.root}" backup run'
        r = subprocess.run(["schtasks", "/Create", "/SC", "DAILY", "/ST", f"{hour:02d}:00", "/TN", task, "/TR", tr, "/F"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        return [f"Task Scheduler task {task}: " + ("created" if r.returncode == 0 else r.stderr.strip() or r.stdout.strip()),
                f"remove with: schtasks /Delete /TN {task} /F"]
    line = f"0 {hour} * * * {' '.join(cmd)}"
    return ["Add this line with `crontab -e`:", line]
