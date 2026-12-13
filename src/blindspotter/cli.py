"""BlindSpotter: see how you use AI assistants, and whether it drifts.

  blindspotter predict             record four guesses about your own use (do this first)
  blindspotter rubrics             fetch the paper's judge rubrics from osf.io/8k6xg (also done on first use)
  blindspotter data                collect your prompts (Claude Code, Codex, ChatGPT/claude.ai exports); free
  blindspotter plan                what classification would send: calls, items, tokens; free
  blindspotter classify --go       send the uncoded prompts to the judge (asks before sending)
  blindspotter report              analysis + report (reports/report.html)
  blindspotter check               the repeat check: data, classify new prompts only, report, compare with last time
  blindspotter validate            code a blind sample yourself (local page), then `validate --score`
  blindspotter robustness --go     recode random samples with other judges; agreement + headline per judge
  blindspotter backup status|run|setup   keep the transcripts drift detection needs

All files live in one workspace folder (default ~/.blindspotter, or --dir / $BLINDSPOTTER_DIR), settings in
settings.toml there.
"""

from __future__ import annotations

import argparse
import json
import sys

from . import analyze, backup, classify, coder, data, predict, report, robust, validate
from .util import Workspace


def _confirm(msg: str, yes: bool) -> bool:
    if yes:
        return True
    if not sys.stdin.isatty():
        print(f"{msg} -- not a terminal; pass --yes to confirm.")
        return False
    return input(f"{msg} [y/N] ").strip().lower() in ("y", "yes")


def _plan_text(plan: dict) -> str:
    if "error" in plan:
        return "  " + plan["error"]
    lines, calls, tin, tout = [], 0, 0, 0
    for k, v in plan.items():
        if k.startswith("_"):
            continue
        if "waits_for" in v:
            lines.append(f"  {k:11} runs after {v['waits_for']} (up to {v.get('upper_bound_items') or '?'} items)")
            continue
        lines.append(f"  {k:11} {v['to_send']:>7,} items to send in {v['calls']:>5,} calls ({v['cached']:,} cached)")
        calls += v["calls"]
        tin += v["input_tokens_est"]
        tout += v["output_tokens_est"]
    lines.append(f"  total       {calls:,} calls now, about {tin / 1e6:.1f}M input and {tout / 1e6:.2f}M output tokens "
                 "(uptake and reversal add a second, smaller round)")
    return "\n".join(lines)


def _classify(ws, cfg, args) -> dict:
    plan = classify.run(ws, cfg, go=False, limit=args.limit)
    print("Classification plan:\n" + _plan_text(plan))
    if "error" in plan:
        return plan
    if not args.go:
        print("\nNothing sent. Add --go to send." )
        return plan
    who = cfg["judge"]["backend"]
    if not _confirm(f"Send these prompts to the judge ({who} / {cfg['judge'].get('model') or 'default model'})?", args.yes):
        return plan
    res = classify.run(ws, cfg, go=True, limit=args.limit, max_calls=args.max_calls)
    print(json.dumps({k: v for k, v in res.items() if not k.startswith("_")}, indent=1))
    return res


def main(argv: list[str] | None = None) -> None:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles and pipes default to a non-UTF-8 code page
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="blindspotter", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default=None, help="workspace folder (default ~/.blindspotter)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("predict")
    p.add_argument("--answers", default=None, help="comma-separated answers, for scripts")
    sub.add_parser("data")
    sub.add_parser("rubrics", help="fetch the paper's judge rubrics from osf.io/8k6xg (done automatically on first use)")
    sub.add_parser("plan")
    for name in ("classify", "check"):
        p = sub.add_parser(name)
        p.add_argument("--go", action="store_true", help="send uncached items to the judge")
        p.add_argument("--yes", action="store_true", help="do not ask before sending")
        p.add_argument("--limit", type=int, default=None, help="at most this many items per judge (pilot)")
        p.add_argument("--max-calls", type=int, default=None, help="stop after this many calls")
    sub.add_parser("report")
    p = sub.add_parser("robustness", help="recode random samples with the judges in [robustness] and compare")
    p.add_argument("--go", action="store_true")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--max-calls", type=int, default=None)
    p = sub.add_parser("validate")
    p.add_argument("--score", action="store_true")
    p.add_argument("--n", type=int, default=120)
    p = sub.add_parser("backup")
    p.add_argument("action", choices=["status", "run", "setup"])
    p.add_argument("--days", type=int, default=3650, help="Claude Code retention to set (setup)")
    p.add_argument("--yes", action="store_true")
    args = ap.parse_args(argv)

    ws = Workspace(args.dir)
    cfg = ws.settings()

    if args.cmd == "predict":
        if predict.latest(ws) and not args.answers:
            print("You already recorded predictions; this adds a new round (the report uses the latest).")
        rec = predict.ask(ws, args.answers.split(",") if args.answers else None)
        print(f"Recorded {rec['recorded_at']}.")
    elif args.cmd == "rubrics":
        from . import osf

        print("Rubrics ready in", osf.cache_dir(), "(" + ", ".join(osf.rubrics()) + ")")
    elif args.cmd == "data":
        _, rep = data.build(ws, cfg)
        print(f"{rep['prompts']:,} prompts" + (f" from {rep.get('first_day')} to {rep.get('last_day')}; " if rep["prompts"] else "")
              + (", ".join(f"{k} {v:,}" for k, v in rep.get("by_tool", {}).items())) + f". Details: {ws.data / 'data_report.json'}")
    elif args.cmd == "plan":
        print(_plan_text(classify.run(ws, cfg, go=False)))
    elif args.cmd == "classify":
        _classify(ws, cfg, args)
    elif args.cmd in ("report", "check"):
        if args.cmd == "check":
            if (ws.backup / "last_run.json").is_file():
                backup.run(ws, cfg)
            data.build(ws, cfg)
            _classify(ws, cfg, args)
        if not predict.latest(ws) and sys.stdin.isatty():
            if _confirm("No predictions recorded. Record them now, before you see any number?", False):
                predict.ask(ws)
        analyze.analyze(ws, cfg)
        robust.analyse(ws, cfg)
        report.build(ws, cfg)
        print(f"Report: {ws.reports / 'report.html'}")
    elif args.cmd == "robustness":
        plan = robust.run(ws, cfg, go=False)
        for tag, v in plan.items():
            print(f"  {tag:14} " + ", ".join(f"{k} {x.get('to_send', 0)} items / {x.get('calls', 0)} calls" for k, x in v.items()))
        if not args.go:
            print("Nothing sent. Add --go to send.")
        elif _confirm("Send these samples to the judges listed in [robustness]?", args.yes):
            robust.run(ws, cfg, go=True, max_calls=args.max_calls)
            analyze.analyze(ws, cfg)
            robust.analyse(ws, cfg)
            report.build(ws, cfg)
            print(f"Report with a robustness section: {ws.reports / 'report.html'}")
    elif args.cmd == "validate":
        if args.score:
            print(json.dumps(validate.score(ws), indent=1))
        else:
            made = validate.sample(ws, n=args.n)
            if made:
                print("Drew " + ", ".join(made))
            coder.serve(ws)
    elif args.cmd == "backup":
        if args.action == "status":
            print("\n".join(backup.status(ws, cfg)))
        elif args.action == "run":
            print(backup.run(ws, cfg))
        else:
            if _confirm(f"Set Claude Code's transcript retention (cleanupPeriodDays) to {args.days} days?", args.yes):
                print(f"updated {backup.set_retention(cfg, args.days)} (old file kept next to it)")
            print(backup.run(ws, cfg))
            if _confirm("Run `blindspotter backup run` once a day automatically?", args.yes):
                print("\n".join(backup.schedule(ws)))
            print("\n".join(backup.status(ws, cfg)))


if __name__ == "__main__":
    main()
