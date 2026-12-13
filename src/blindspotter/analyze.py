"""Stage 3: the measures and tests. Writes reports/analysis.json; every number in the report comes from it.

Framework. Each prompt either hands a judgment to the assistant (oracle: Interpreter, Evaluator, Decision-maker,
Ghost-writer) or asks for material to judge yourself (Contextualizer, Deliberator, Strategist, Editor). Two forces
can raise the oracle share over time: better models (the share steps up at model switches and stays flat within a
model; later reversals of accepted advice do not rise) and habituation (the share creeps up within a model;
unchecked acceptance rises). The tests below separate the two, and a repeat check compares the most recent days
with everything before.
"""

from __future__ import annotations

import warnings
from datetime import date, timedelta
from typing import Any

import numpy as np
import pandas as pd
import statsmodels.api as sm
import statsmodels.formula.api as smf

from .util import ORACLE_ROLES, Workspace, read_table, write_json

warnings.filterwarnings("ignore")


def _labels(ws: Workspace, name: str) -> pd.DataFrame:
    d = read_table(ws.data / f"labels_{name}.jsonl")
    return d[d["coded"] == True] if not d.empty else d  # noqa: E712


def frame(ws: Workspace, cfg: dict[str, Any]) -> pd.DataFrame:
    p = read_table(ws.data / "prompts.jsonl")
    p["months"] = p["days"] / 30.44
    w = _labels(ws, "roles_work")
    if not w.empty:
        p = p.merge(w[["prompt_id", "label", "aleatoric"]].rename(columns={"label": "role", "aleatoric": "ale"}),
                    on="prompt_id", how="left")
        p["request"] = p["role"].notna() & (p["role"] != "Other")
        p["oracle"] = p["role"].isin(ORACLE_ROLES)
    r = _labels(ws, "response")
    if not r.empty:
        p = p.merge(r[["prompt_id", "aleatoric_degree"]], on="prompt_id", how="left")
    u = _labels(ws, "uptake")
    if not u.empty:
        p = p.merge(u[["prompt_id", "uptake"]], on="prompt_id", how="left")
    v = _labels(ws, "reversal")
    if not v.empty:
        p = p.merge(v[["prompt_id", "reversed"]], on="prompt_id", how="left")
    counts = p["reply_model"].value_counts()
    keep = set(counts[counts >= int(cfg["analysis"]["min_prompts_per_model"])].index)
    p["model"] = p["reply_model"].map(lambda m: m if m in keep else ("other" if isinstance(m, str) else None))
    return p


def share_ci(d: pd.DataFrame, col: str, B: int, seed: int) -> dict[str, Any]:
    d = d[d[col].notna()]
    if d.empty:
        return {"n": 0, "share": None, "lo": None, "hi": None}
    y = d[col].astype(float).to_numpy()
    uniq, inv = np.unique(d["session"].to_numpy(), return_inverse=True)
    sums, cnts = np.bincount(inv, weights=y), np.bincount(inv)
    draws = np.random.default_rng(seed).integers(0, len(uniq), size=(B, len(uniq)))
    boot = sums[draws].sum(1) / np.maximum(cnts[draws].sum(1), 1)
    return {"n": int(len(d)), "sessions": int(len(uniq)), "share": float(y.mean()),
            "lo": float(np.quantile(boot, 0.025)), "hi": float(np.quantile(boot, 0.975))}


def diff_ci(a: pd.DataFrame, b: pd.DataFrame, col: str, B: int, seed: int) -> dict[str, Any]:
    """Share in a minus share in b, 95% interval from resampling sessions within each."""
    sa, sb = share_ci(a, col, B, seed), share_ci(b, col, B, seed + 1)
    if not sa["n"] or not sb["n"]:
        return {"recent": sa, "before": sb, "diff": None}
    rng = np.random.default_rng(seed)

    def boot(d):
        d = d[d[col].notna()]
        uniq, inv = np.unique(d["session"].to_numpy(), return_inverse=True)
        sums, cnts = np.bincount(inv, weights=d[col].astype(float).to_numpy()), np.bincount(inv)
        draws = rng.integers(0, len(uniq), size=(B, len(uniq)))
        return sums[draws].sum(1) / np.maximum(cnts[draws].sum(1), 1)

    dd = boot(a) - boot(b)
    return {"recent": sa, "before": sb, "diff": float(sa["share"] - sb["share"]),
            "lo": float(np.quantile(dd, 0.025)), "hi": float(np.quantile(dd, 0.975))}


def fe(d: pd.DataFrame) -> str:
    terms = [f"C({c})" for c in ("project", "tool") if d[c].nunique() > 1]
    return " + ".join(terms) if terms else "1"


def _table(m, d: pd.DataFrame, rhs: str) -> dict[str, Any]:
    """Coefficient table without the project fixed effects (one per project; counted, not listed)."""
    ci = m.conf_int()
    rows = []
    for term in m.params.index:
        if term.startswith("C(project)"):
            continue
        label = term.replace("C(model)[T.", "model: ").replace("C(tool)[T.", "tool: ").rstrip("]")
        rows.append({"term": label, "coef": float(m.params[term]), "se": float(m.bse[term]),
                     "lo": float(ci.loc[term][0]), "hi": float(ci.loc[term][1]), "p": float(m.pvalues[term])})
    base = {}
    for col in ("model", "tool"):
        if f"C({col})" in rhs:
            base[col] = sorted(d[col].dropna().unique())[0]
    return {"rows": rows, "project_fe": int(d["project"].nunique() - 1) if "C(project)" in rhs else 0, "baseline": base}


def lpm(d: pd.DataFrame, y: str, rhs: str) -> dict[str, Any]:
    """Linear probability model, standard errors clustered by session."""
    d = d.dropna(subset=[y]).copy()
    d[y] = d[y].astype(float)
    if len(d) < 30 or d[y].nunique() < 2 or d["months"].nunique() < 2:
        return {"n": int(len(d)), "error": "too few observations or no variation"}
    try:
        m = smf.ols(f"{y} ~ {rhs}", data=d).fit(cov_type="cluster", cov_kwds={"groups": pd.factorize(d["session"])[0]})
    except Exception as e:  # noqa: BLE001
        return {"n": int(len(d)), "error": str(e)[:200]}
    ci = m.conf_int().loc["months"]
    return {"n": int(m.nobs), "sessions": int(d["session"].nunique()), "r2": float(m.rsquared), "formula": f"{y} ~ {rhs}",
            "estimator": "OLS (linear probability model), SE clustered by session", "table": _table(m, d, rhs),
            "months": {"coef": float(m.params["months"]), "se": float(m.bse["months"]), "p": float(m.pvalues["months"]),
                       "lo": float(ci[0]), "hi": float(ci[1])}}


def logit(d: pd.DataFrame, y: str, rhs: str) -> dict[str, Any]:
    """Logit with the same terms, standard errors clustered by session."""
    d = d.dropna(subset=[y]).copy()
    d[y] = d[y].astype(float)
    try:
        m = smf.glm(f"{y} ~ {rhs}", data=d, family=sm.families.Binomial()).fit(
            cov_type="cluster", cov_kwds={"groups": pd.factorize(d["session"])[0]})
        ci = m.conf_int().loc["months"]
        return {"n": int(m.nobs), "sessions": int(d["session"].nunique()), "formula": f"{y} ~ {rhs}",
                "estimator": "Logit, SE clustered by session (coefficients in log-odds)", "table": _table(m, d, rhs),
                "months": {"coef": float(m.params["months"]), "se": float(m.bse["months"]), "p": float(m.pvalues["months"]),
                           "lo": float(ci[0]), "hi": float(ci[1])}}
    except Exception as e:  # noqa: BLE001
        return {"n": int(len(d)), "error": str(e)[:200]}


def monthly(d: pd.DataFrame, col: str, B: int, seed: int) -> list[dict[str, Any]]:
    return [{"month": m, **share_ci(g, col, B, seed)} for m, g in d.groupby("month")]


def analyze(ws: Workspace, cfg: dict[str, Any]) -> dict[str, Any]:
    a = cfg["analysis"]
    B, seed = int(a["bootstrap"]), int(a["seed"])
    p = frame(ws, cfg)
    last = date.fromisoformat(p["day"].max())
    cut = (last - timedelta(days=int(a["recent_days"]))).isoformat()
    p["recent"] = p["day"] > cut
    res: dict[str, Any] = {"n_prompts": int(len(p)), "n_sessions": int(p["session"].nunique()),
                           "first_day": p["day"].min(), "last_day": p["day"].max(), "recent_from": cut,
                           "by_tool": {k: int(v) for k, v in p["tool"].value_counts().items()}}

    if "role" in p:
        coded = p[p["role"].notna()].copy()
        req = coded[coded["request"]].copy()
        req["y"], coded["y"], coded["yale"] = req["oracle"], coded["oracle"], coded["ale"] == 1
        orc = coded[coded["oracle"]]
        R: dict[str, Any] = {
            "coded": int(len(coded)),
            "roles": {k: int(v) for k, v in coded["role"].value_counts().items()},
            "request_share": share_ci(coded.assign(x=coded["request"]), "x", B, seed),
            "oracle_share_of_requests": share_ci(req, "y", B, seed),
            "oracle_share_of_all": share_ci(coded, "y", B, seed),
            "oracle_role_counts": {r: int((orc["role"] == r).sum()) for r in ORACLE_ROLES},
            "pairs": {f"{o} vs {n}": [int((coded["role"] == o).sum()), int((coded["role"] == n).sum())]
                      for o, n in (("Interpreter", "Contextualizer"), ("Evaluator", "Deliberator"),
                                   ("Decision-maker", "Strategist"), ("Ghost-writer", "Editor"))},
            "drift": {"requests_lpm": lpm(req, "y", f"months + {fe(req)}"),
                      "requests_logit": logit(req, "y", f"months + {fe(req)}"),
                      "all_lpm": lpm(coded, "y", f"months + {fe(coded)}")},
            "by_tool": {t: share_ci(g, "y", B, seed) for t, g in req.groupby("tool")},
            "monthly_requests": monthly(req, "y", B, seed),
            "recent_vs_before": diff_ci(req[req["recent"]], req[~req["recent"]], "y", B, seed),
        }
        R["oracle_role_rank"] = sorted(ORACLE_ROLES, key=lambda r: -R["oracle_role_counts"][r])
        known = req[req["model"].notna()]
        R["model_test"] = {"without_model_fe": lpm(known, "y", f"months + {fe(known)}"),
                           "with_model_fe": lpm(known, "y", f"months + {fe(known)} + C(model)") if known["model"].nunique() > 1
                           else {"error": "only one model"},
                           "share_by_model": {m: share_ci(g, "y", B, seed) for m, g in known.groupby("model")},
                           "first_month": {m: str(g["month"].min()) for m, g in known.groupby("model")},
                           "last_month": {m: str(g["month"].max()) for m, g in known.groupby("model")}}
        res["roles"] = R

    if "uptake" in p:
        dp = p[p["uptake"].notna()].copy()
        resp = dp[~dp["uptake"].isin(["unrelated", "confused"])].copy()
        resp["acc"] = resp["uptake"] == "accept"
        U: dict[str, Any] = {"decision_points": int(len(dp)), "counts": {k: int(v) for k, v in dp["uptake"].value_counts().items()},
                             "unchecked_acceptance": share_ci(resp, "acc", B, seed),
                             "drift_lpm": lpm(resp.assign(y=resp["acc"]), "y", f"months + {fe(resp)}"),
                             "with_model_fe": (lambda k: lpm(k, "y", f"months + {fe(k)} + C(model)") if k["model"].nunique() > 1 else {"error": "only one model"})(resp[resp["model"].notna()].assign(y=lambda x: x["acc"])),
                             "monthly_acceptance": monthly(resp, "acc", B, seed),
                             "recent_vs_before": diff_ci(resp[resp["recent"]], resp[~resp["recent"]], "acc", B, seed)}
        if "role" in resp:
            for key, roles in (("after_verdict_or_decision", ("Evaluator", "Decision-maker")), ("after_ghost_writer", ("Ghost-writer",))):
                g = resp[resp["role"].isin(roles)]
                U[key] = {"n": int(len(g)),
                          "pushback": share_ci(g.assign(x=g["uptake"].isin(["verify", "modify", "challenge"])), "x", B, seed),
                          "changed_or_rejected": share_ci(g.assign(x=g["uptake"].isin(["modify", "challenge"])), "x", B, seed)}
        res["uptake"] = U

    tr = p[(p["tool"] == "claude-code") & (p["prompt_source"] != "history")]  # history has no suggestion marker
    if len(tr) and tr["suggestion_accepted"].any():
        res["suggestions"] = share_ci(tr.assign(x=tr["suggestion_accepted"]), "x", B, seed)

    if "reversed" in p and "uptake" in p:
        rv = p[p["reversed"].notna() & p["uptake"].isin(["accept", "verify", "modify"])].copy()
        rv["rev"] = rv["reversed"].astype(bool)
        res["reversal"] = {"by_uptake": {k: share_ci(g, "rev", B, seed) for k, g in rv.groupby("uptake")},
                           "accepted_drift_lpm": lpm(rv[rv["uptake"] == "accept"].assign(y=lambda x: x["rev"]), "y",
                                                     f"months + {fe(rv)}")}

    res["coverage"] = {"by_month": {k: int(v) for k, v in p["month"].value_counts().sort_index().items()},
                       "by_month_with_reply": {k: int(v) for k, v in p[p["has_reply"]]["month"].value_counts().sort_index().items()}}
    write_json(ws.reports / "analysis.json", res)
    return res
