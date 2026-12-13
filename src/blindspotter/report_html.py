"""The report page (reports/report.html): plain-language answers first, a chart per question, every technical term
explained on hover, a contents index on the left, and a technical appendix with data, measures, identification and
estimation, all regression tables, labelling quality and the record. Built only from reports/analysis.json, the
predictions, data/data_report.json, reports/robustness.json, validation scores and the call ledger.
"""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any

from . import predict
from .util import Workspace

E = html.escape
FK = "Fleiss' kappa"
ORACLE_ROLES = ("Interpreter", "Evaluator", "Decision-maker", "Ghost-writer")
OR, BL, GR, GN, LN = "var(--or)", "var(--bl)", "var(--gr)", "var(--gn)", "var(--ln)"
PAPER = ('Cheng, Ibrahim, Liu, Lam, Padmakumar, Madibekov, Yang and Jurafsky, "LLMs as Oracles: How Users Turn To LLMs '
         'for Subjective Personal Questions", arXiv 2609.14849 (2026)')

TIPS = {
    "judgment request": "A message that asks the AI to take part in a judgment: interpret something, evaluate it, "
    "decide something, or write text that goes out under your name. Plain task instructions such as 'run the tests' "
    "or 'fix the bug' are not judgment requests. The study calls them role requests.",
    "verdict": "The AI gives the answer and you take it as the judgment: is this good, what should I do, what does "
    "this mean, or a finished text. The study calls these oracle requests, after an oracle whose answers are taken as "
    "final. The four kinds: Evaluator, Decision-maker, Interpreter, Ghost-writer.",
    "material": "The AI supplies material and you make the judgment: possible readings (Contextualizer), arguments "
    "for and against (Deliberator), options (Strategist), or improvements to your own draft (Editor).",
    "recommendation": "An AI reply that recommends something or gives a verdict, followed by your next message. "
    "Technically: the study's reply rubric rates the reply's 'aleatoric degree' at 2 (substantial) or 3 (strong).",
    "accepted without checking": "Your next message goes along with the recommendation without asking for evidence, "
    "changing it or arguing against it. Share of all recommendations you replied to with accept, verify, modify or "
    "challenge; off-topic replies are left out.",
    "pushback": "Your next message checks the recommendation (verify), changes it (modify) or argues against it "
    "(challenge).",
    "taken back": "A later message in the same project, within the set number of days, says the advice you had "
    "followed was wrong or reverses it. Only messages with correction words are checked, and the labelling model must "
    "read them as undoing the advice. Reversals you never wrote down are missed, so the true share is higher.",
    "labelling model": "The AI model that read each message and answered fixed questions about it (the study's "
    "rubrics). Its answers are the data. Check them with blindspotter validate (your own reading) and blindspotter "
    "robustness (other models).",
    "95% interval": "The range in which the true value most likely lies, given how many messages and conversations "
    "there are. Computed by resampling whole conversations. A wide interval means little data behind the number.",
    "pp": "Percentage points: the difference between two percentages. From 40% to 42% is +2 pp.",
    "per month": "Average change of the share per month, comparing messages within the same project, so a switch to "
    "another project does not count as a change in habits.",
    "within the same model": "The change over time among messages the same AI model answered. It removes differences "
    "between models, so what remains is your own change.",
    "p": "How often a trend at least this large would appear by chance if there were no trend at all. Below 0.05 is "
    "the usual threshold for 'clear'. Above it, the data cannot tell the trend apart from noise.",
    "kappa": "Agreement between two labellers, corrected for agreement by chance. 0 = chance, 1 = perfect. Above 0.8 "
    "counts as almost perfect, 0.6 to 0.8 as substantial, 0.4 to 0.6 as moderate.",
    "Fleiss' kappa": "Kappa for more than two labellers at once.",
    "conversation": "One session with the AI tool, from start to end.",
    "project": "The folder the AI tool was started in, used as a stand-in for the project you worked on.",
    "fixed effect": "A separate baseline for each group (each project or each model). The trend is then estimated "
    "only from changes within groups.",
    "clustered": "Messages in one conversation are not independent (same topic, same mood). Clustered standard errors "
    "treat each conversation as one unit of information, which keeps the intervals honest.",
    "linear probability model": "An ordinary regression on a 0/1 outcome. Its coefficients read directly as changes "
    "in probability.",
    "logit": "A regression built for 0/1 outcomes. Coefficients are in log-odds; used only to check that the linear "
    "model gives the same answer.",
    "R²": "Share of the variation in the outcome that the regression explains. Low values are normal for 0/1 outcomes "
    "at the level of single messages.",
    "intercept": "The fitted value for the baseline group at month 0. With project fixed effects the baseline is one "
    "arbitrary project, so the intercept has no substantive meaning.",
    "typed prompt only": "Some tools delete old conversations and keep only what you typed (Claude Code after 30 days "
    "by default). For those messages the AI's reply, the answering model and your reaction are unknown.",
}


def T(term: str, key: str | None = None) -> str:
    return (f'<span class="t" tabindex="0">{E(term)}<span class="tip" role="tooltip">{E(TIPS[key or term])}</span>'
            f'</span>')


def pct(x: float | None, d: int = 0) -> str:
    return "–" if x is None else f"{100 * x:.{d}f}%"


def ok(s: Any) -> bool:
    return isinstance(s, dict) and s.get("share") is not None


def ival(s: dict[str, Any] | None, d: int = 1) -> str:
    if not ok(s):
        return "–"
    return f"{pct(s['share'], d)} <span class='mut'>[{pct(s['lo'], d)}, {pct(s['hi'], d)}], n = {s['n']:,}</span>"


def has_trend(m: Any) -> bool:
    return isinstance(m, dict) and "months" in m


def pp(m: dict[str, Any] | None) -> str:
    if not has_trend(m):
        return "not estimated" + (f" ({E(m['error'])})" if isinstance(m, dict) and m.get("error") else "")
    c = m["months"]
    return (f"{100 * c['coef']:+.1f} pp {T('per month')} <span class='mut'>[{100 * c['lo']:+.1f}, "
            f"{100 * c['hi']:+.1f}], {T('p')} = {c['p']:.2f}</span>")


def direction(m: Any) -> str | None:
    if not has_trend(m):
        return None
    c = m["months"]
    return "rose" if c["lo"] > 0 else "fell" if c["hi"] < 0 else "flat"


def mon(m: str, fmt: str = "%b") -> str:
    try:
        return datetime.strptime(m, "%Y-%m").strftime(fmt)
    except ValueError:
        return m


# ---------------------------------------------------------------- charts (inline SVG)
def svg_monthly(series: list[dict[str, Any]], band: tuple[float, float] | None = None, band_label: str = "") -> str:
    pts = [s for s in series if ok(s)]
    if len(pts) < 2:
        return "<p class='mut'>Too few months for a chart.</p>"
    W, H, L, R, TP, B = 680, 250, 46, 14, 14, 34
    n = len(pts)
    x = lambda i: L + (W - L - R) * (i + 0.5) / n
    y = lambda v: TP + (H - TP - B) * (1 - v)
    o = [f'<svg viewBox="0 0 {W} {H}" class="chart" role="img">']
    for g in (0, .25, .5, .75, 1):
        o.append(f'<line x1="{L}" x2="{W - R}" y1="{y(g):.1f}" y2="{y(g):.1f}" stroke="{LN}"/>'
                 f'<text x="{L - 6}" y="{y(g) + 4:.1f}" text-anchor="end" class="ax">{int(g * 100)}%</text>')
    if band:
        o.append(f'<rect x="{L}" y="{y(band[1]):.1f}" width="{W - L - R}" height="{y(band[0]) - y(band[1]):.1f}" '
                 f'fill="{GN}" opacity=".12"/><text x="{W - R - 4}" y="{y(band[1]) + 13:.1f}" text-anchor="end" '
                 f'class="ax" style="fill:{GN}">{E(band_label)}</text>')
    hi = " ".join(f"{x(i):.1f},{y(s['hi']):.1f}" for i, s in enumerate(pts))
    lo = " ".join(f"{x(i):.1f},{y(s['lo']):.1f}" for i, s in reversed(list(enumerate(pts))))
    o.append(f'<polygon points="{hi} {lo}" fill="{OR}" opacity=".16"/>')
    line = " ".join(f"{x(i):.1f},{y(s['share']):.1f}" for i, s in enumerate(pts))
    o.append(f'<polyline points="{line}" fill="none" stroke="{OR}" stroke-width="2.5"/>')
    for i, s in enumerate(pts):
        o.append(f'<circle cx="{x(i):.1f}" cy="{y(s["share"]):.1f}" r="4" fill="{OR}"><title>{s["month"]}: '
                 f'{pct(s["share"])} [{pct(s["lo"])}, {pct(s["hi"])}], n = {s["n"]}</title></circle>'
                 f'<text x="{x(i):.1f}" y="{H - 16}" text-anchor="middle" class="ax">{mon(s["month"])}</text>'
                 f'<text x="{x(i):.1f}" y="{H - 3}" text-anchor="middle" class="ax sm">n={s["n"]}</text>')
    return "".join(o) + "</svg>"


def svg_bars(items: list[tuple[str, int, str]]) -> str:
    W, row = 680, 30
    mx = max([v for _, v, _ in items] + [1])
    o = [f'<svg viewBox="0 0 {W} {row * len(items) + 8}" class="chart" role="img">']
    for i, (lab, v, c) in enumerate(items):
        w = (W - 380) * v / mx
        yy = 4 + i * row
        o.append(f'<text x="300" y="{yy + 18}" text-anchor="end" class="lab">{E(lab)}</text>'
                 f'<rect x="310" y="{yy + 4}" width="{max(w, 1):.1f}" height="{row - 10}" rx="3" fill="{c}"/>'
                 f'<text x="{316 + w:.1f}" y="{yy + 18}" class="lab">{v:,}</text>')
    return "".join(o) + "</svg>"


def svg_dots(items: list[tuple[str, dict[str, Any]]], band: tuple[float, float] | None = None, band_label: str = "") -> str:
    items = [(lab, s) for lab, s in items if ok(s)]
    if not items:
        return ""
    W, row, L, R, TOP = 680, 34, 200, 20, 22
    H = row * len(items) + 30 + TOP
    x = lambda v: L + (W - L - R) * v
    o = [f'<svg viewBox="0 0 {W} {H}" class="chart" role="img">']
    if band:
        o.append(f'<rect x="{x(band[0]):.1f}" y="0" width="{x(band[1]) - x(band[0]):.1f}" height="{H - 24}" '
                 f'fill="{GN}" opacity=".12"/><text x="{x(band[0]) + 4:.1f}" y="14" class="ax" style="fill:{GN}">'
                 f'{E(band_label)}</text>')
    for g in (0, .25, .5, .75, 1):
        o.append(f'<line x1="{x(g):.1f}" x2="{x(g):.1f}" y1="0" y2="{H - 24}" stroke="{LN}"/>'
                 f'<text x="{x(g):.1f}" y="{H - 8}" text-anchor="middle" class="ax">{int(g * 100)}%</text>')
    for i, (lab, s) in enumerate(items):
        yy = 20 + TOP + i * row
        o.append(f'<text x="{L - 10}" y="{yy + 4}" text-anchor="end" class="lab">{E(lab)}</text>'
                 f'<line x1="{x(s["lo"]):.1f}" x2="{x(s["hi"]):.1f}" y1="{yy}" y2="{yy}" stroke="{OR}" stroke-width="3" '
                 f'opacity=".45"/><circle cx="{x(s["share"]):.1f}" cy="{yy}" r="6" fill="{OR}"><title>'
                 f'{pct(s["share"], 1)} [{pct(s["lo"], 1)}, {pct(s["hi"], 1)}], n = {s["n"]}</title></circle>'
                 f'<text x="{x(s["hi"]) + 8:.1f}" y="{yy + 4}" class="ax">{pct(s["share"])} (n={s["n"]:,})</text>')
    return "".join(o) + "</svg>"


def svg_stack(parts: list[tuple[str, int, str]]) -> str:
    W, tot = 680, sum(v for _, v, _ in parts) or 1
    o, x0 = [f'<svg viewBox="0 0 {W} 74" class="chart" role="img">'], 0.0
    for lab, v, c in parts:
        w = W * v / tot
        o.append(f'<rect x="{x0:.1f}" y="0" width="{w:.1f}" height="38" fill="{c}"><title>{E(lab)}: {v:,} '
                 f'({pct(v / tot)})</title></rect>')
        if w > 50:
            o.append(f'<text x="{x0 + w / 2:.1f}" y="24" text-anchor="middle" class="lab" style="fill:#fff">'
                     f'{pct(v / tot)}</text>')
        if w > 40:
            o.append(f'<text x="{x0 + w / 2:.1f}" y="58" text-anchor="middle" class="ax">{E(lab)}</text>')
        x0 += w
    return "".join(o) + "</svg>"


def svg_coverage(by: dict[str, int], reply: dict[str, int]) -> str:
    months = sorted(by)
    if not months:
        return ""
    W, H, L, B = 680, 220, 46, 30
    mx = max(by.values()) or 1
    bw = (W - L - 10) / len(months)
    y = lambda v: 10 + (H - 10 - B) * (1 - v / mx)
    o = [f'<svg viewBox="0 0 {W} {H}" class="chart" role="img">']
    for i, m in enumerate(months):
        x0, t, h = L + i * bw + 4, reply.get(m, 0), by[m] - reply.get(m, 0)
        o.append(f'<rect x="{x0:.1f}" y="{y(t):.1f}" width="{bw - 8:.1f}" height="{y(0) - y(t):.1f}" fill="{BL}">'
                 f'<title>{m}: {t:,} with reply</title></rect><rect x="{x0:.1f}" y="{y(t + h):.1f}" '
                 f'width="{bw - 8:.1f}" height="{y(t) - y(t + h):.1f}" fill="{GR}"><title>{m}: {h:,} typed prompt only'
                 f'</title></rect><text x="{x0 + (bw - 8) / 2:.1f}" y="{H - 10}" text-anchor="middle" class="ax">'
                 f'{mon(m)}</text>')
    o.append(f'<text x="{L - 6}" y="{y(mx) + 4:.1f}" text-anchor="end" class="ax">{mx:,}</text>'
             f'<text x="{L - 6}" y="{y(0) + 4:.1f}" text-anchor="end" class="ax">0</text>')
    return "".join(o) + "</svg>"


def reg_table(m: dict[str, Any] | None) -> str:
    if not isinstance(m, dict) or "table" not in m:
        return f"<p class='mut'>{pp(m)}.</p>"
    t = m["table"]
    meta = (f"<p class='regmeta'><code>{E(m['formula'])}</code><br>{E(m['estimator'])} · n = {m['n']:,} · "
            f"conversations (clusters) = {m.get('sessions', '–')} · project fixed effects = {t['project_fe']}"
            + (f" · {T('R²')} = {m['r2']:.3f}" if "r2" in m else "") + "</p>")
    rows = "".join(
        f"<tr{' class=hl' if r['term'] == 'months' else ''}><td>{T('intercept') if r['term'] == 'Intercept' else E(r['term'])}"
        f"</td><td>{r['coef']:+.4f}</td><td>{r['se']:.4f}</td><td>[{r['lo']:+.4f}, {r['hi']:+.4f}]</td>"
        f"<td>{r['p']:.3f}</td></tr>" for r in t["rows"])
    base = ("<p class='note'>Relative to " + ", ".join(f"{k} = {E(str(v))}" for k, v in t["baseline"].items())
            + ".</p>") if t.get("baseline") else ""
    return (meta + "<table class='num'><tr><th>Term</th><th>Coefficient</th><th>SE</th><th>95% interval</th>"
            f"<th>p</th></tr>{rows}</table>{base}")


# ---------------------------------------------------------------- page
def build(ws: Workspace, cfg: dict[str, Any], A: dict[str, Any], D: dict[str, Any], V: dict[str, Any],
          RB: dict[str, Any], prev: dict[str, Any] | None, calls: int, spent: float) -> str:
    P = predict.latest(ws)
    R, U, RV = A.get("roles", {}), A.get("uptake", {}), A.get("reversal", {})
    mt = R.get("model_test", {})
    an = cfg["analysis"]
    osr, acc = R.get("oracle_share_of_requests"), U.get("unchecked_acceptance")
    spar, ghost = U.get("after_verdict_or_decision", {}), U.get("after_ghost_writer", {})
    trend, trend_wm = R.get("drift", {}).get("requests_lpm"), mt.get("with_model_fe")
    mr = [s for s in R.get("monthly_requests", []) if ok(s)]
    sbm = mt.get("share_by_model", {})
    first = mt.get("first_month", {})
    models = sorted(sbm, key=lambda m: (first.get(m, "9999"), m))
    named = [m for m in models if m != "other" and ok(sbm[m])]
    nm = lambda m: m.replace("claude-", "")
    bu = RV.get("by_uptake", {})

    toc: list[tuple[str, str, int]] = []
    body: list[str] = []
    a = body.append

    def sec(i: str, title: str) -> None:
        toc.append((i, title, 2))
        a(f'<h2 id="{i}">{E(title)}</h2>')

    tools = ", ".join(f"{k} {v:,}" for k, v in A.get("by_tool", {}).items())
    a(f"<p class='mut'>BlindSpotter report, {datetime.now().day} {datetime.now():%B %Y}. {A.get('n_prompts', 0):,} messages you typed "
      f"between {A.get('first_day')} and {A.get('last_day')} ({E(tools)}). Terms with a dotted underline explain "
      f"themselves when you point at them.</p>")
    a("<div class='proto'><b>Experimental prototype.</b> BlindSpotter is an experimental prototype (version 0.1). An AI model labels your messages, and those labels have not been checked against human coding. Commands and output may change. Read the numbers as a starting point for reflection, not as a reliable measurement.</div>")
    if not V:
        a(f"<div class='warn'><b>Not checked by you yet.</b> A {T('labelling model')} labelled these messages. Run "
          f"<code>blindspotter validate</code> to label a small blind sample yourself and see how well it agrees.</div>")

    # -------------------------------------------------------- summary
    sec("summary", "In short")
    cards = []
    if ok(osr):
        req = R.get("request_share", {})
        cards.append(("How often you ask for the verdict", pct(osr["share"]),
                      f"of your {T('judgment request')}s ask the AI for the {T('verdict')} rather than for "
                      f"{T('material')} to judge yourself. {pct(req.get('share'))} of all your messages are judgment "
                      f"requests."))
    if len(mr) >= 2 and has_trend(trend):
        d = direction(trend)
        head = {"rose": "It rose", "fell": "It fell", "flat": "No clear change"}[d]
        cards.append((head, f"{100 * trend['months']['coef']:+.1f} pp",
                      f"{T('per month')} in the verdict share, compared within the same project ({T('p')} = "
                      f"{trend['months']['p']:.2f}). Month by month: {pct(mr[0]['share'])} in "
                      f"{mon(mr[0]['month'], '%B')}, {pct(mr[-1]['share'])} in {mon(mr[-1]['month'], '%B')}."))
    if ok(acc):
        cards.append(("Advice you took as it came", pct(acc["share"]),
                      f"of the AI's {T('recommendation')}s you {T('accepted without checking')}."
                      + (f" After asking for a verdict, you {T('pushed back', 'pushback')} in "
                         f"{pct(spar['pushback']['share'])}." if ok(spar.get("pushback")) else "")))
    if ok(bu.get("accept")):
        cards.append(("Later taken back", pct(bu["accept"]["share"]),
                      f"of the advice you accepted without checking, you later {T('took back', 'taken back')}. A rough "
                      f"measure: it only sees reversals you wrote down."))
    a("<div class='cards'>" + "".join(f"<div class='card'><div class='ct'>{E(t)}</div><div class='big'>{b}</div>"
                                      f"<p>{p}</p></div>" for t, b, p in cards) + "</div>")

    # -------------------------------------------------------- predictions
    sec("predictions", "Your guesses against the data")
    if P:
        ans = P["answers"]
        rows = []

        def judge(s, rng):
            if not ok(s) or rng is None:
                return "–", ""
            if s["lo"] >= rng[0] and s["hi"] <= rng[1]:
                return "Correct", "gn"
            if s["hi"] < rng[0]:
                return "Lower than you thought", "rd"
            if s["lo"] > rng[1]:
                return "Higher than you thought", "rd"
            return "Can't tell: the interval overlaps your range", "mut"
        lab, rng = predict.range_of("oracle_share", ans["oracle_share"])
        rows.append(("Share of judgment requests that ask for the verdict", lab, ival(osr), *judge(osr, rng)))
        obs = direction(trend)
        rows.append(("How that share changed", ans["trend"], pp(trend),
                     *(("Correct", "gn") if obs == ans["trend"] else ("Different", "rd") if obs else ("–", ""))))
        lab, rng = predict.range_of("acceptance", ans["acceptance"])
        rows.append(("Recommendations accepted without checking", lab, ival(acc), *judge(acc, rng)))
        rank = R.get("oracle_role_rank", [])
        rows.append(("Most frequent kind of verdict request", ans["top_role"], E(rank[0]) if rank else "–",
                     *(("Correct", "gn") if rank and rank[0] == ans["top_role"] else ("Different", "rd") if rank else ("–", ""))))
        a(f"<p>You answered these before seeing any number ({E(P['recorded_at'][:10])}).</p>"
          "<table><tr><th>Question</th><th>Your guess</th><th>Data</th><th>Verdict</th></tr>" + "".join(
              f"<tr><td>{E(q)}</td><td>{E(g)}</td><td>{d}</td><td><b class='{c}'>{E(v)}</b></td></tr>"
              for q, g, d, v, c in rows) + "</table>")
    else:
        a("<p>No guesses recorded. Run <code>blindspotter predict</code> before the next report: the gap between what "
          "you think you do and what you do is often the most useful result.</p>")
    if prev:
        ch = []
        for lab, now, then in (("Verdict share", osr, prev.get("roles", {}).get("oracle_share_of_requests")),
                               ("Accepted without checking", acc, prev.get("uptake", {}).get("unchecked_acceptance"))):
            if ok(now) and ok(then):
                ch.append(f"<li>{lab}: {pct(then['share'])} → {pct(now['share'])} (n {then['n']:,} → {now['n']:,})</li>")
        if ch:
            a(f"<h3>Since your last check ({E(str(prev.get('last_day')))})</h3><ul>{''.join(ch)}</ul>")

    # -------------------------------------------------------- 1
    roles = R.get("roles", {})
    if roles:
        sec("verdicts", "How often you ask the AI to decide")
        expl = {"Decision-maker": "what should I do?", "Evaluator": "is this good?", "Ghost-writer": "write it for me",
                "Interpreter": "what does this mean?", "Editor": "improve my draft",
                "Strategist": "what are my options?", "Deliberator": "what speaks for and against?",
                "Contextualizer": "what could this mean?"}
        a(f"<p>Of your {T('judgment request')}s, {pct((osr or {}).get('share'))} ask for the {T('verdict')} "
          f"({T('95% interval')} {pct((osr or {}).get('lo'))} to {pct((osr or {}).get('hi'))}). The chart counts each "
          f"kind of request. Orange: the AI decides. Blue: you decide.</p>")
        a(svg_bars([(f"{r} ({expl[r]})", int(roles.get(r, 0)), OR if r in ORACLE_ROLES else BL) for r in expl]))
        a(f"<p class='read'><b>How to read it.</b> Each orange kind has a blue partner that asks for the same help but "
          f"leaves the judgment with you: Evaluator ({roles.get('Evaluator', 0):,}) vs Deliberator "
          f"({roles.get('Deliberator', 0):,}), Decision-maker ({roles.get('Decision-maker', 0):,}) vs Strategist "
          f"({roles.get('Strategist', 0):,}), Interpreter ({roles.get('Interpreter', 0):,}) vs Contextualizer "
          f"({roles.get('Contextualizer', 0):,}), Ghost-writer ({roles.get('Ghost-writer', 0):,}) vs Editor "
          f"({roles.get('Editor', 0):,}). A long orange bar with a short blue partner means you mostly ask for the "
          f"answer, not the reasons.</p>")

    # -------------------------------------------------------- 2
    if mr:
        sec("drift", "Has it changed over time?")
        a(f"<p>The share of your judgment requests that ask for the verdict, month by month. Shaded band: the "
          f"{T('95% interval')}; n: judgment requests that month.</p>")
        a(svg_monthly(mr))
        a(f"<p>From {pct(mr[0]['share'])} in {mon(mr[0]['month'], '%B')} to {pct(mr[-1]['share'])} in "
          f"{mon(mr[-1]['month'], '%B')}. Compared within the same {T('project')}: {pp(trend)}. Part of a raw change "
          f"can come from which projects you worked on; the within-project number removes that.</p>")
        if named:
            a(f"<p>Did newer models change how you ask? Share for each model that answered at least "
              f"{an['min_prompts_per_model']} messages, in the order you started using them:</p>")
            a(svg_dots([(nm(m), sbm[m]) for m in models]))
            a(f"<p class='read'><b>How to read it.</b> If newer models made you hand over more, the dots move right "
              f"towards the bottom. Here: {nm(named[0])} {pct(sbm[named[0]]['share'])}, {nm(named[-1])} "
              f"{pct(sbm[named[-1]]['share'])}. Comparing messages {T('within the same model')} over time: "
              f"{pp(trend_wm)}. If you used each model in a different period, model and time explain the same change "
              f"and the data cannot separate them.</p>")

    # -------------------------------------------------------- 3
    if U:
        sec("uptake", "What you do with the AI's recommendations")
        c = U.get("counts", {})
        a(f"<p>{U.get('decision_points', 0):,} AI replies were {T('recommendation')}s. The labelling model read your next "
          f"message and sorted it:</p>")
        a(svg_stack([("accept", c.get("accept", 0), OR), ("verify", c.get("verify", 0), "#74a7f0"),
                     ("modify", c.get("modify", 0), "#2f6fdb"), ("challenge", c.get("challenge", 0), "#1c4aa0"),
                     ("off topic", c.get("unrelated", 0) + c.get("confused", 0), "#98a2b3")]))
        a(f"<p>\"Off topic\" means your next message did not respond to the recommendation or showed you had not "
          f"understood it. Leaving those out, you {T('accepted without checking')} {ival(acc)}. Per month:</p>")
        rng = predict.range_of("acceptance", P["answers"]["acceptance"])[1] if P else None
        a(svg_monthly(U.get("monthly_acceptance", []), rng, "your guess" if rng else ""))
        a(f"<p>Trend: {pp(U.get('drift_lpm'))}; {T('within the same model')}: {pp(U.get('with_model_fe'))}.</p>")
        extra = []
        if ok(spar.get("pushback")):
            extra.append(f"After asking for a verdict or a decision, you {T('pushed back', 'pushback')} in "
                         f"{ival(spar['pushback'])}.")
        if ok(ghost.get("changed_or_rejected")):
            extra.append(f"After asking the AI to write something, you changed or rejected the first draft in "
                         f"{ival(ghost['changed_or_rejected'])}.")
        if extra:
            a("<p>" + " ".join(extra) + "</p>")
        a("<p class='read'><b>How to read it.</b> The orange part is advice you followed as it came. A share that grows "
          "month by month is the pattern to watch. Months with small n rest on few conversations.</p>")

    # -------------------------------------------------------- 4
    if bu:
        sec("reversal", "Advice you later took back")
        a(f"<p>Within {an['reversal_window_days']} days, you {T('took back', 'taken back')} "
          + "; ".join(f"{ival(bu.get(k))} of advice you {w}" for k, w in (("accept", "accepted without checking"),
                                                                       ("verify", "checked first"),
                                                                       ("modify", "changed")) if ok(bu.get(k)))
          + f". Trend for accepted advice: {pp(RV.get('accepted_drift_lpm'))}.</p>")
        a("<div class='warn'><b>Read with care.</b> Whether a later message undoes earlier advice is a hard call for a "
          "labelling model; different models can disagree a lot here. Run <code>blindspotter robustness</code> to see "
          "how much. The measure also misses every reversal you never wrote down.</div>")

    # -------------------------------------------------------- 5
    if RB:
        sec("trust", "How far to trust the labels")
        a(f"<p>Several labelling models coded the same random sample. If they land on the same side of your guess, the "
          f"result does not depend on which model labelled.</p>")
        for key, title in (("roles_work", "Verdict share of judgment requests, by labelling model"),
                           ("uptake", "Accepted without checking, by labelling model")):
            h = RB.get(key, {}).get("headline", {})
            if h:
                rng = None
                if P:
                    rng = predict.range_of("oracle_share" if key == "roles_work" else "acceptance",
                                           P["answers"]["oracle_share" if key == "roles_work" else "acceptance"])[1]
                a(f"<h4>{title}</h4>" + svg_dots([(k, s) for k, s in h.items()], rng, "your guess" if rng else ""))
        best = [p for p in RB.get("roles_work", {}).get("pairs", []) if p.get("kappa") is not None]
        if best:
            top = max(best, key=lambda p: p["kappa"])
            a(f"<p class='read'><b>How to read it.</b> The closest pair, {E(top['a'])} and {E(top['b'])}, gave the same "
              f"label to {pct(top['agreement'])} of messages ({T('kappa')} {top['kappa']:.2f}). Full tables in the "
              f"appendix.</p>")

    # -------------------------------------------------------- limits
    sec("limits", "Limits")
    a("<ul><li><b>A model labels, not you.</b> Agreement between models is not agreement with your own reading; "
      "<code>blindspotter validate</code> measures the latter.</li>"
      f"<li><b>Missing replies.</b> For messages where only the {T('typed prompt only', 'typed prompt only')} survives, "
      "the sections on recommendations and taken-back advice and the model comparison have no data. <code>blindspotter backup</code> stops that loss.</li>"
      "<li><b>The model comparison is not a test of the models.</b> If you choose models for some tasks, each model's "
      "share also reflects the tasks you gave it.</li>"
      "<li><b>Projects are folders.</b> Work started from one general folder counts as one project.</li></ul>")

    # ======================================================== technical appendix
    toc.append(("appendix", "Technical appendix", 1))
    a('<h1 id="appendix" class="apx">Technical appendix</h1>')

    def asec(i: str, title: str) -> None:
        toc.append((i, title, 3))
        a(f'<h2 id="{i}">{E(title)}</h2>')

    asec("a-data", "A.1 Data")
    cov = A.get("coverage", {})
    a(f"<p>{A.get('n_prompts', 0):,} messages you typed in {A.get('n_sessions', 0):,} {T('conversation')}s, "
      f"{A.get('first_day')} to {A.get('last_day')} ({E(tools)}). Messages per month. Blue: with the AI's reply. "
      f"Gray: {T('typed prompt only')}.</p>")
    a(svg_coverage(cov.get("by_month", {}), cov.get("by_month_with_reply", {})))
    lo = D.get("left_out", {})
    if lo:
        a("<p>Left out before analysis (not typed by you, or not a message):</p><table class='num'><tr><th>Rule</th>"
          "<th>Entries</th></tr>" + "".join(f"<tr><td>{E(k.replace('_', ' '))}</td><td>{v:,}</td></tr>"
                                            for k, v in sorted(lo.items(), key=lambda kv: -kv[1])) + "</table>")
    if first:
        a("<table class='num'><tr><th>Answering model</th><th>First month</th><th>Last month</th><th>Judgment requests"
          "</th></tr>" + "".join(f"<tr><td>{E(m)}</td><td>{first.get(m, '–')}</td><td>"
                                 f"{mt.get('last_month', {}).get(m, '–')}</td><td>{sbm[m]['n']:,}</td></tr>"
                                 for m in models if ok(sbm.get(m))) + "</table>")

    asec("a-measures", "A.2 Measures and labelling")
    a(f"<p><b>Rubrics.</b> Judgment requests and their kind: the role rubric v2.3 of {E(PAPER)}, from the authors' "
      f"release (osf.io/8k6xg), word for word, with three marked additions for work use. Recommendations: the "
      f"authors' reply rubric, word for word; a reply is a recommendation when its aleatoric degree is ≥ "
      f"{an['decision_min_degree']}. Reactions and reversals: BlindSpotter's own rubrics.</p>")
    a(f"<p><b>Labelling.</b> {E(cfg['judge']['backend'])} / {E(str(cfg['judge'].get('model') or 'default'))}, "
      f"{cfg['judge'].get('batch', 20)} items per call in random order; every answer stored, so a rebuild needs no new "
      f"calls.</p><p><b>Outcomes</b> (0/1 per message):</p><ul>"
      "<li><i>verdict request</i>: role ∈ {Evaluator, Decision-maker, Interpreter, Ghost-writer}, among judgment "
      "requests (role ≠ Other);</li><li><i>accepted without checking</i>: reaction = accept, among {accept, verify, "
      "modify, challenge};</li><li><i>pushback</i>: reaction ∈ {verify, modify, challenge} after Evaluator or "
      "Decision-maker requests;</li><li><i>first draft changed or rejected</i>: reaction ∈ {modify, challenge} after "
      f"Ghost-writer requests;</li><li><i>taken back</i>: a later message in the same project within "
      f"{an['reversal_window_days']} days, pre-selected by correction words, that the labelling model reads as undoing "
      f"the recommendation.</li></ul><p><b>Intervals</b>: percentile bootstrap, {an['bootstrap']:,} draws, resampling "
      f"whole conversations. <b>Time</b>: <code>months</code> = days since your first message / 30.44.</p>")

    asec("a-ident", "A.3 Identification and estimation")
    a("<p><b>Question.</b> Did your way of asking change over time, and was it newer models or your own habit? The "
      "design is descriptive: it measures change within your own history. It does not estimate a causal effect of any "
      "model.</p>"
      "<p><b>Trend.</b> For message <i>i</i> in project <i>p</i> at time <i>t</i> (in months):</p>"
      "<div class='eq'>y<sub>ipt</sub> = α<sub>p</sub> + β · months<sub>t</sub> + ε<sub>ipt</sub></div>"
      f"<p>a {T('linear probability model')} with project {T('fixed effect')}s α<sub>p</sub> (and tool effects if you "
      f"use several tools), standard errors {T('clustered')} by conversation. β is the average change per month, "
      "comparing messages within the same project. The fixed effects absorb permanent differences between projects, "
      "so a shift of your time towards verdict-heavy projects does not show up as drift. What identifies β is the "
      "timing of messages within each project.</p>"
      "<p><b>Newer models or habit.</b> Adding a fixed effect γ<sub>m</sub> for the answering model:</p>"
      "<div class='eq'>y<sub>ipmt</sub> = α<sub>p</sub> + γ<sub>m</sub> + β<sub>w</sub> · months<sub>t</sub> + "
      "ε<sub>ipmt</sub></div>"
      f"<p>γ<sub>m</sub> absorbs level differences between models; β<sub>w</sub> comes only from messages the same model "
      f"answered at different dates ({T('within the same model')}). That needs models whose periods overlap (A.1). The "
      f"shorter the overlap, the more time and model move together and the wider the interval of β<sub>w</sub>. Models "
      f"with fewer than {an['min_prompts_per_model']} messages are pooled as \"other\".</p>"
      "<table><tr><th>Pattern</th><th>Newer models predict</th><th>Habit predicts</th><th>Your data</th></tr>"
      f"<tr><td>Verdict share within a model</td><td>flat</td><td>rises</td><td>{pp(trend_wm)}</td></tr>"
      f"<tr><td>Accepted without checking</td><td>may rise</td><td>rises</td><td>{pp(U.get('drift_lpm'))}</td></tr>"
      f"<tr><td>Accepted advice taken back</td><td>does not rise</td><td>does not fall</td>"
      f"<td>{pp(RV.get('accepted_drift_lpm'))}</td></tr></table>"
      f"<p><b>Checks.</b> A {T('logit')} model with the same terms (R2); all messages as base instead of judgment "
      f"requests (R3); other labelling models (A.5, with <code>blindspotter robustness</code>).</p>"
      "<p><b>Threats.</b></p><ul><li><i>You choose models.</i> γ<sub>m</sub> mixes the model with the tasks you gave it; "
      "β<sub>w</sub> is unaffected as long as the task mix per model is stable over time.</li><li><i>Labelling error.</i> "
      "One labelling model codes every month, so its errors shift levels; they shift the trend only if your writing "
      "changed in a way the model reads differently.</li><li><i>Missing replies.</i> Reaction, reversal and model "
      "regressions use only months with replies.</li><li><i>Linear trend.</i> β summarises a straight line; the monthly "
      "charts show the shape.</li></ul>")

    asec("a-reg", "A.4 Regression tables")
    a(f"<p>Outcome 1 or 0 per message. The <code>months</code> row (highlighted) is the trend: ×100 = {T('pp')} per "
      f"month. Project fixed effects are counted, not listed. The {T('intercept')} has no substantive meaning.</p>")
    for k, t, m in (("R1", "Verdict share of judgment requests: trend", R.get("drift", {}).get("requests_lpm")),
                    ("R2", "Same, logit check", R.get("drift", {}).get("requests_logit")),
                    ("R3", "Verdict share of all messages: trend", R.get("drift", {}).get("all_lpm")),
                    ("R4", "Verdict share, known model: without model effects", mt.get("without_model_fe")),
                    ("R5", "Verdict share, known model: trend within the same model", mt.get("with_model_fe")),
                    ("R6", "Accepted without checking: trend", U.get("drift_lpm")),
                    ("R7", "Accepted without checking: trend within the same model", U.get("with_model_fe")),
                    ("R8", "Accepted advice taken back: trend", RV.get("accepted_drift_lpm"))):
        a(f"<h4>{k}. {E(t)}</h4>" + reg_table(m))

    if RB:
        asec("a-robust", "A.5 Labelling quality")
        names = {"roles_work": ("Kind of request", "verdict vs not"), "response": ("Reply is a recommendation",
                 "recommendation vs not"), "uptake": ("Reaction to a recommendation", "accept vs not")}
        for key, r in RB.items():
            title, binlab = names.get(key, (key, "yes/no"))
            kf = lambda v: "–" if v is None else f"{v:.2f}"
            a(f"<h4>{title}</h4><table class='num'><tr><th>Labellers</th><th>n</th><th>Same label</th><th>Kappa</th>"
              f"<th>Kappa, {binlab}</th></tr>" + "".join(
                  f"<tr><td>{E(p['a'])} · {E(p['b'])}</td><td>{p['n']}</td><td>{pct(p['agreement'])}</td>"
                  f"<td>{kf(p['kappa'])}</td><td>{kf(p['binary_kappa'])}</td></tr>" for p in r.get("pairs", []))
              + "</table>")
            al = r.get("all")
            if al and al.get("fleiss") is not None:
                a(f"<p class='note'>All {len(al['coders'])} on {al['n']} common items: {T(FK)} "
                  f"{kf(al['fleiss'])} ({kf(al['fleiss_binary'])} on {binlab}); all agree on {pct(al['unanimous'])}.</p>")

    asec("a-record", "A.6 Record" if RB else "A.5 Record")
    if V:
        a("<p><b>Your validation.</b> " + "; ".join(f"{E(k)}: kappa {v['kappa']:.2f} (n = {v['n']})" for k, v in V.items()
                                                    if v.get("kappa") is not None) + ".</p>")
    a(f"<p><b>Calls.</b> {calls:,} labelling calls logged" + (f", reported cost ${spent:,.2f}" if spent else "")
      + ".</p>" + (f"<p><b>Guesses</b> recorded {E(P['recorded_at'])}.</p>" if P else "")
      + f"<p><b>Method.</b> {E(PAPER)}. BlindSpotter 0.1, an experimental prototype, github.com/bhanneke/BlindSpotter.</p>")

    nav = "".join(f'<a href="#{i}" class="l{lv}">{E(t)}</a>' for i, t, lv in toc)
    return PAGE.replace("__NAV__", nav).replace("__BODY__", "\n".join(body))


PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>BlindSpotter report</title>
<style>
:root{--ink:#1d2330;--mut:#667085;--ln:#e4e7ec;--bg:#fff;--soft:#f6f7f9;--card:#fff;--or:#e8590c;--bl:#2f6fdb;--gr:#98a2b3;--gn:#2f9e44;--rd:#c92a2a;--tipbg:#1d2330;--read:#f1f6ff;--warn:#fff4e6;--hl:#fff4e6}
@media(prefers-color-scheme:dark){:root{--ink:#e8e6e1;--mut:#9aa1ad;--ln:#2e323b;--bg:#16171a;--soft:#1d1f24;--card:#1d1f24;--or:#f47230;--bl:#4d8bf0;--gr:#5d6470;--gn:#51cf66;--rd:#ff6b6b;--tipbg:#000;--read:#18233a;--warn:#33240f;--hl:#33240f}}
*{box-sizing:border-box}body{margin:0;font:16px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:var(--ink);background:var(--bg)}
nav{position:fixed;top:0;left:0;bottom:0;width:250px;overflow:auto;padding:26px 16px;border-right:1px solid var(--ln);background:var(--soft)}
nav .h{font-weight:800;margin:0 0 14px 8px;font-size:16px}nav .h span{color:var(--or)}
nav a{display:block;padding:5px 8px;border-radius:6px;color:var(--ink);text-decoration:none;font-size:14px;line-height:1.35}
nav a:hover{background:var(--ln)}nav a.on{background:var(--read);color:var(--bl);font-weight:600}
nav a.l1{margin-top:18px;font-weight:700;border-top:1px solid var(--ln);border-radius:0;padding-top:14px}nav a.l3{padding-left:18px;font-size:13px}
main{margin-left:250px;padding:40px 56px 120px;max-width:1000px}
h1{font-size:32px;line-height:1.2;margin:0 0 8px}h1.apx{margin-top:80px;padding-top:30px;border-top:3px solid var(--ink)}
h2{font-size:23px;margin:56px 0 12px}h3{font-size:18px;margin:26px 0 8px}h4{margin:26px 0 6px;font-size:16px}
h1,h2,h3,h4{scroll-margin-top:20px}.mut{color:var(--mut)}.note{color:var(--mut);font-size:14px}.gn{color:var(--gn)}.rd{color:var(--rd)}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:14px;margin:18px 0}
.card{border:1px solid var(--ln);border-radius:12px;padding:16px;background:var(--card)}
.card .ct{font-weight:700;font-size:15px}.card .big{font-size:32px;font-weight:800;color:var(--or);margin:4px 0;line-height:1.15}.card p{margin:0;font-size:14.5px}
table{border-collapse:collapse;width:100%;margin:12px 0;font-size:14.5px}
th{text-align:left;font-size:12.5px;text-transform:uppercase;letter-spacing:.04em;color:var(--mut);border-bottom:2px solid var(--ln);padding:6px 8px}
td{border-bottom:1px solid var(--ln);padding:7px 8px;vertical-align:top}table.num td{font-variant-numeric:tabular-nums}tr.hl td{background:var(--hl);font-weight:600}
.chart{width:100%;height:auto;margin:10px 0 4px;display:block}.ax{font-size:12px;fill:var(--mut)}.ax.sm{font-size:10px}.lab{font-size:13px;fill:var(--ink)}
.read{background:var(--read);border-left:4px solid var(--bl);padding:12px 16px;border-radius:0 8px 8px 0}
.warn{background:var(--warn);border-left:4px solid var(--or);padding:12px 16px;border-radius:0 8px 8px 0;margin:14px 0}
.proto{border:1px solid var(--or);border-radius:10px;padding:10px 14px;margin:14px 0;font-size:14.5px}.proto b{color:var(--or)}
.eq{font-family:"Times New Roman",serif;font-size:19px;text-align:center;margin:14px 0;font-style:italic}
.regmeta{font-size:13.5px;color:var(--mut);margin:4px 0}code{font-size:13px;background:var(--soft);padding:1px 4px;border-radius:4px}
.t{border-bottom:1.5px dotted var(--bl);cursor:help;position:relative;outline:none}
.t .tip{display:none;position:absolute;left:0;top:calc(100% + 6px);z-index:20;width:320px;padding:10px 12px;border-radius:8px;background:var(--tipbg);color:#fff;font-size:13.5px;line-height:1.45;font-weight:400;font-style:normal;text-transform:none;letter-spacing:0;box-shadow:0 6px 20px rgba(0,0,0,.25)}
.t:hover .tip,.t:focus .tip{display:block}
@media(max-width:900px){nav{position:static;width:auto;border-right:0;border-bottom:1px solid var(--ln)}main{margin-left:0;padding:24px 18px}}
@media print{nav{display:none}main{margin:0}}
</style></head><body>
<nav><div class="h">Blind<span>Spotter</span></div>__NAV__</nav>
<main><h1>How you use AI assistants</h1>
__BODY__
</main>
<script>
const links=[...document.querySelectorAll('nav a')],map=new Map(links.map(a=>[a.getAttribute('href').slice(1),a]));
const ob=new IntersectionObserver(es=>{es.forEach(e=>{if(e.isIntersecting){links.forEach(l=>l.classList.remove('on'));const l=map.get(e.target.id);if(l)l.classList.add('on')}})},{rootMargin:'0px 0px -75% 0px'});
document.querySelectorAll('main [id]').forEach(h=>ob.observe(h));
document.querySelectorAll('.t').forEach(t=>t.addEventListener('mouseenter',()=>{const tip=t.querySelector('.tip');tip.style.left='0';
 const r=tip.getBoundingClientRect();if(r.right>innerWidth-12)tip.style.left=(innerWidth-12-r.right)+'px'}));
</script></body></html>"""
