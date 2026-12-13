"""Stage 4: reports/report.md and reports/report.html (figures embedded), built only from reports/analysis.json,
the predictions, the validation scores and the call ledger. Each run also keeps a dated copy of analysis.json in
reports/history/, so a repeat check can say what changed since the last one."""

from __future__ import annotations

import base64
import io
import json
from datetime import datetime
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from . import predict, report_html  # noqa: E402
from .util import Workspace, read_json, write_json  # noqa: E402

PAPER = ('Cheng, Ibrahim, Liu, Lam, Padmakumar, Madibekov, Yang and Jurafsky, "LLMs as Oracles: How Users Turn To LLMs '
         'for Subjective Personal Questions", arXiv 2609.14849 (2026)')


def pct(x: Any, d: int = 1) -> str:
    return "–" if x is None else f"{100 * x:.{d}f}%"


def ci(s: dict[str, Any] | None) -> str:
    if not s or s.get("share") is None:
        return "not available"
    return f"{pct(s['share'])} [{pct(s['lo'])}, {pct(s['hi'])}], n = {s['n']:,}"


def coef(m: dict[str, Any] | None) -> str:
    if not m or "months" not in m:
        return "not estimated" + (f" ({m['error']})" if m and m.get("error") else "")
    c = m["months"]
    return f"{100 * c['coef']:+.2f} pp per month [{100 * c['lo']:+.2f}, {100 * c['hi']:+.2f}], p = {c['p']:.3f}"


def direction(m: dict[str, Any] | None) -> str | None:
    if not m or "months" not in m:
        return None
    c = m["months"]
    return "rose" if c["lo"] > 0 else "fell" if c["hi"] < 0 else "flat"


def verdict(s: dict[str, Any] | None, rng) -> str:
    if not s or s.get("share") is None or rng is None:
        return "–"
    lo, hi = rng
    if s["lo"] >= lo and s["hi"] <= hi:
        return "matches"
    if s["hi"] < lo:
        return "lower than you thought"
    if s["lo"] > hi:
        return "higher than you thought"
    return "can't tell (interval straddles your range)"


def _fig(series: list[dict[str, Any]], title: str) -> str | None:
    pts = [s for s in series if s.get("share") is not None]
    if len(pts) < 2:
        return None
    x = list(range(len(pts)))
    fig, ax = plt.subplots(figsize=(7, 3.4), dpi=130)
    ax.plot(x, [s["share"] for s in pts], color="#2b5d8a", marker="o", lw=1.8)
    ax.fill_between(x, [s["lo"] for s in pts], [s["hi"] for s in pts], color="#2b5d8a", alpha=0.15, lw=0)
    ax.set_xticks(x, [s["month"][2:] for s in pts], fontsize=8)
    ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0))
    ax.set_title(title, fontsize=10, loc="left")
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def build(ws: Workspace, cfg: dict[str, Any]) -> str:
    A = read_json(ws.reports / "analysis.json", {})
    D = read_json(ws.data / "data_report.json", {})
    V = read_json(ws.validation / "scores.json", {})
    P = predict.latest(ws)
    hist = sorted((ws.reports / "history").glob("analysis-*.json")) if (ws.reports / "history").is_dir() else []
    prev = next((x for x in (read_json(h) for h in reversed(hist)) if x != A), None)  # last check that differs
    R, U, RV = A.get("roles", {}), A.get("uptake", {}), A.get("reversal", {})
    spent, calls = 0.0, 0
    if ws.ledger.is_file():
        for line in ws.ledger.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            spent += r.get("cost_usd") or 0.0
            calls += 1

    L: list[str] = []
    a = L.append
    a("# How I use AI assistants\n")
    a(f"*BlindSpotter report, {datetime.now():%Y-%m-%d %H:%M}. {A.get('n_prompts', 0):,} prompts from "
      f"{A.get('first_day')} to {A.get('last_day')} ({', '.join(f'{k} {v:,}' for k, v in A.get('by_tool', {}).items())}).*\n")
    a("> **Experimental prototype.** BlindSpotter is an experimental prototype (version 0.1). An AI model labels your messages, and those labels have not been checked against human coding. Commands and output may change. Read the numbers as a starting point for reflection, not as a reliable measurement.\n")
    if not V:
        a("> **Unvalidated.** A model coded these prompts and nobody has checked it against your own reading. "
          "Run `blindspotter validate` to code a blind sample and get the agreement (kappa).\n")

    a("## At a glance\n")
    a(f"- **Oracle share**: of the prompts that ask the AI to take a role in a judgment, {ci(R.get('oracle_share_of_requests'))} "
      f"ask it to supply the judgment itself. That is {pct((R.get('oracle_share_of_all') or {}).get('share'))} of all prompts.")
    a(f"- **Drift**: {coef(R.get('drift', {}).get('requests_lpm'))} (controlling for project and tool).")
    rvb = R.get("recent_vs_before", {})
    if rvb.get("diff") is not None:
        flag = " **← higher than before**" if rvb["lo"] > 0 else " (lower than before)" if rvb["hi"] < 0 else ""
        a(f"- **Last {cfg['analysis']['recent_days']} days vs before**: {pct(rvb['recent']['share'])} vs "
          f"{pct(rvb['before']['share'])}, difference {100 * rvb['diff']:+.1f} pp [{100 * rvb['lo']:+.1f}, {100 * rvb['hi']:+.1f}]{flag}.")
    a(f"- **Unchecked acceptance** of the AI's recommendations: {ci(U.get('unchecked_acceptance'))}; "
      f"trend {coef(U.get('drift_lpm'))}.")
    for k, s in RV.get("by_uptake", {}).items():
        a(f"- Recommendations you went along with ({k}) and later reversed within {cfg['analysis']['reversal_window_days']} days: {ci(s)}.")
    a("")

    if P:
        a(f"## Your predictions (recorded {P['recorded_at']})\n")
        a("| Question | You said | Observed | |\n|---|---|---|---|")
        lab, rng = predict.range_of("oracle_share", P["answers"]["oracle_share"])
        a(f"| Oracle share | {lab} | {ci(R.get('oracle_share_of_requests'))} | {verdict(R.get('oracle_share_of_requests'), rng)} |")
        obs = direction(R.get("drift", {}).get("requests_lpm"))
        a(f"| Trend | {P['answers']['trend']} | {obs or '–'} | {'matches' if obs == P['answers']['trend'] else '–' if obs is None else 'differs'} |")
        lab, rng = predict.range_of("acceptance", P["answers"]["acceptance"])
        a(f"| Unchecked acceptance | {lab} | {ci(U.get('unchecked_acceptance'))} | {verdict(U.get('unchecked_acceptance'), rng)} |")
        rank = R.get("oracle_role_rank", [])
        a(f"| Most frequent oracle role | {P['answers']['top_role']} | {rank[0] if rank else '–'} | "
          f"{'matches' if rank and rank[0] == P['answers']['top_role'] else '–' if not rank else 'differs'} |\n")
    else:
        a("## Your predictions\n\nNone recorded. Run `blindspotter predict` before reading further next time.\n")

    a("## What kind of help you ask for\n")
    a("Each pair below asks for the same kind of help; the first hands the judgment to the AI, the second keeps it with you.\n")
    a("| Oracle (AI settles it) | | You settle it | |\n|---|---|---|---|")
    for k, (o, n) in R.get("pairs", {}).items():
        on, nn = k.split(" vs ")
        a(f"| {on} | {o:,} | {nn} | {n:,} |")
    a("")
    img = _fig(R.get("monthly_requests", []), "Oracle share of role requests by month")
    if img:
        a(f"![oracle share by month](data:image/png;base64,{img})\n")

    a("## Is it the models or is it you?\n")
    mt = R.get("model_test", {})
    a(f"- Trend without separating models: {coef(mt.get('without_model_fe'))}.")
    a(f"- **Trend within the same model**: {coef(mt.get('with_model_fe'))}. A rise here is your own drift, not a new model.")
    for m, s in mt.get("share_by_model", {}).items():
        a(f"- {m}: {ci(s)}")
    if R.get("by_tool") and len(R["by_tool"]) > 1:
        a("\nBy tool: " + "; ".join(f"{t} {ci(s)}" for t, s in R["by_tool"].items()) + ".")
    a("")

    a("## What you do with recommendations\n")
    a(f"- Decision points (replies that recommend or judge, followed by your next message): {U.get('decision_points', 0):,}; "
      f"{', '.join(f'{k} {v:,}' for k, v in U.get('counts', {}).items())}.")
    vd = U.get("after_verdict_or_decision", {})
    gw = U.get("after_ghost_writer", {})
    a(f"- After asking for a verdict or a decision, you pushed back (checked, changed or challenged) in {ci(vd.get('pushback'))}.")
    a(f"- After asking the AI to write for you, you changed or rejected the first draft in {ci(gw.get('changed_or_rejected'))}.")
    if A.get("suggestions"):
        a(f"- You sent Claude Code's own suggested next prompt as is in {ci(A['suggestions'])} of Claude Code prompts.")
    img = _fig(U.get("monthly_acceptance", []), "Unchecked acceptance by month")
    if img:
        a(f"\n![acceptance by month](data:image/png;base64,{img})")
    a("")

    if prev:
        a(f"## Since the last check ({prev.get('last_day')})\n")
        for label, now, then in (("Oracle share", R.get("oracle_share_of_requests"), prev.get("roles", {}).get("oracle_share_of_requests")),
                                 ("Unchecked acceptance", U.get("unchecked_acceptance"), prev.get("uptake", {}).get("unchecked_acceptance"))):
            if now and then and now.get("share") is not None and then.get("share") is not None:
                a(f"- {label}: {pct(then['share'])} → {pct(now['share'])} (n {then['n']:,} → {now['n']:,}).")
        a("")

    RB = read_json(ws.reports / "robustness.json", {})
    if RB:
        a("## Robustness of the coding\n")
        a("The same random sample, coded by several judges. Kappa: 1 = perfect agreement, 0 = no better than chance.\n")
        kf = lambda v: "–" if v is None else f"{v:.2f}"
        labels = {"roles_work": ("Role rubric", "oracle share of role requests"), "response": ("Response rubric", "share of replies that recommend or judge"),
                  "uptake": ("Uptake rubric", "unchecked acceptance")}
        for name, r in RB.items():
            lab, head = labels[name]
            a(f"**{lab}**\n")
            a("| Judges | n | agreement | kappa | kappa on the yes/no split |\n|---|---|---|---|---|")
            for q in r["pairs"]:
                a(f"| {q['a']} vs {q['b']} | {q['n']} | {pct(q['agreement'])} | {kf(q['kappa'])} | {kf(q['binary_kappa'])} |")
            al = r.get("all")
            if al:
                a(f"\nAll {len(al['coders'])} coders on {al['n']} common items: Fleiss' kappa {kf(al['fleiss'])} "
                  f"({kf(al['fleiss_binary'])} on the yes/no split); all agree on {pct(al['unanimous'])}.")
            a("\n" + head.capitalize() + " by judge, same sample: " + "; ".join(f"{k} {ci(s)}" for k, s in r["headline"].items()) + ".\n")
    a("## Regression details\n")
    a("The regressions behind every trend above. The outcome is 1 or 0 per prompt or reply; `months` counts months "
      "since your first prompt, so its coefficient is the change per month (×100 = percentage points in the linear "
      "models). Project fixed effects compare like with like and are counted, not listed. Standard errors are "
      "clustered by session. Model and tool coefficients are relative to the baseline named under the table.\n")
    REGS = [("Share that asked the AI to decide: trend", R.get("drift", {}).get("requests_lpm")),
            ("Same, logit check", R.get("drift", {}).get("requests_logit")),
            ("Share of all prompts that asked the AI to decide: trend", R.get("drift", {}).get("all_lpm")),
            ("Share that asked the AI to decide, known answering model: without model effects", mt.get("without_model_fe")),
            ("Same, with model effects (trend within the same model)", mt.get("with_model_fe")),
            ("Accepted without checking: trend", U.get("drift_lpm")),
            ("Accepted without checking: with model effects", U.get("with_model_fe")),
            ("Taken back later, after accepting: trend", RV.get("accepted_drift_lpm"))]
    for i, (title, m) in enumerate(REGS, start=1):
        a(f"**R{i}. {title}**\n")
        if not m or "table" not in m:
            a("Not estimated" + (f" ({m['error']})" if m and m.get("error") else "") + ".\n")
            continue
        tb = m["table"]
        a(f"`{m['formula']}` · {m['estimator']} · n = {m['n']:,} · sessions = {m.get('sessions', '–')} · "
          f"project fixed effects = {tb['project_fe']}" + (f" · R² = {m['r2']:.3f}" if "r2" in m else "") + "\n")
        a("| Term | Coefficient | SE | 95% interval | p |\n|---|---|---|---|---|")
        for r in tb["rows"]:
            a(f"| {r['term']} | {r['coef']:+.4f} | {r['se']:.4f} | [{r['lo']:+.4f}, {r['hi']:+.4f}] | {r['p']:.3f} |")
        if tb.get("baseline"):
            a("\nBaseline: " + ", ".join(f"{k} = {v}" for k, v in tb["baseline"].items()) + ".")
        a("")
    a("## Coverage and limits\n")
    cov = A.get("coverage", {})
    a("Prompts by month (with the AI's reply in brackets; uptake, reversal and the model test need the reply): "
      + ", ".join(f"{m} {n:,} ({cov.get('by_month_with_reply', {}).get(m, 0):,})" for m, n in cov.get("by_month", {}).items()) + ".\n")
    a("A model codes the prompts; the labels carry its errors. Reversal counts only later messages with correction "
      "words that the judge reads as undoing a recommendation, so it is a lower bound and a proxy: what you later undid, "
      "not what was wrong. You choose models for some tasks, so the model comparison describes what came with each "
      "model. Months without full transcripts (only prompt history) count for the oracle share but not for uptake. "
      "Run `blindspotter backup` so the history keeps growing.\n")
    if V:
        a("Validation: " + "; ".join(f"{k} kappa {v['kappa']:.2f} (n = {v['n']})" for k, v in V.items() if v.get("kappa") is not None) + ".\n")
    a(f"Judge: {cfg['judge']['backend']} / {cfg['judge'].get('model') or 'default'}; {calls:,} calls logged"
      + (f", reported cost ${spent:.2f}" if spent else "") + ".\n")
    a(f"Method: {PAPER}. Role and response rubrics from the authors' release (osf.io/8k6xg); uptake and reversal are "
      f"this tool's extensions. Dropped: {sum(D.get('left_out', {}).values()):,} entries that were not typed prompts "
      f"(see data/data_report.json).\n")
    md = "\n".join(L) + "\n"
    (ws.reports / "report.md").write_text(md, encoding="utf-8")
    (ws.reports / "report.html").write_text(report_html.build(ws, cfg, A, D, V, RB, prev, calls, spent), encoding="utf-8")
    (ws.reports / "history").mkdir(exist_ok=True)
    if not hist or read_json(hist[-1]) != A:
        write_json(ws.reports / "history" / f"analysis-{datetime.now():%Y%m%d-%H%M%S}.json", A)
    return md


def _html(md: str) -> str:
    """A small Markdown-to-HTML pass, enough for this report (headings, lists, tables, emphasis, images)."""
    import html
    import re

    out, in_list, table = [], False, []

    def inline(s: str) -> str:
        imgs = {}

        def keep(m):
            imgs[f"@@{len(imgs)}@@"] = f'<img alt="{html.escape(m.group(1))}" src="{m.group(2)}">'
            return f"@@{len(imgs) - 1}@@"

        s = re.sub(r"!\[([^\]]*)\]\((data:[^)]+)\)", keep, s)
        s = html.escape(s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"(?<!\*)\*(?!\s)(.+?)\*", r"<em>\1</em>", s)
        s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
        for k, v in imgs.items():
            s = s.replace(k, v)
        return s

    def flush_table():
        if table:
            rows = [r for r in table if not re.match(r"^\|[-| ]+\|$", r)]
            cells = [[c.strip() for c in r.strip("|").split("|")] for r in rows]
            h = "".join(f"<th>{inline(c)}</th>" for c in cells[0])
            b = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in cells[1:])
            out.append(f"<table><thead><tr>{h}</tr></thead><tbody>{b}</tbody></table>")
            table.clear()

    for line in md.splitlines():
        if line.startswith("|"):
            table.append(line)
            continue
        flush_table()
        if line.startswith("- "):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{inline(line[2:])}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if line.startswith("## "):
            out.append(f"<h2>{inline(line[3:])}</h2>")
        elif line.startswith("# "):
            out.append(f"<h1>{inline(line[2:])}</h1>")
        elif line.startswith("> "):
            out.append(f"<blockquote>{inline(line[2:])}</blockquote>")
        elif line.strip():
            out.append(f"<p>{inline(line)}</p>")
    flush_table()
    if in_list:
        out.append("</ul>")
    css = ("body{font:15px/1.55 -apple-system,system-ui,sans-serif;max-width:860px;margin:24px auto;padding:0 16px;color:#1d1d1b;background:#fafaf8}"
           "@media (prefers-color-scheme:dark){body{color:#e8e6e1;background:#16171a}th,td{border-color:#33343a!important}}"
           "table{border-collapse:collapse;margin:8px 0;width:100%}th,td{border:1px solid #ddd;padding:4px 8px;text-align:left;vertical-align:top}"
           "img{max-width:100%;background:#fff;border-radius:6px}blockquote{border-left:3px solid #b5651d;margin:8px 0;padding:4px 12px}"
           "code{font-size:13px}")
    return f'<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BlindSpotter report</title><style>{css}</style></head><body>{"".join(out)}</body></html>'
