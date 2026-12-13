"""Robustness of the coding: recode random samples with other judges and measure agreement.

  blindspotter robustness          plan: calls per judge, nothing sent
  blindspotter robustness --go     recode the samples, then rebuild the report with a robustness section

Samples are drawn at random (not stratified) and fixed in data/robust/sample.json, so every judge codes the same
items and each judge's headline shares on the sample are fair estimates for the whole history:
- prompts with the role rubric, replies with the response rubric, and the main run's decision points with the
  uptake rubric (the same decision points for every judge, so the comparison isolates the judge).
For each pair of judges (the main run included as "main"): agreement and Cohen's kappa on the full label and on the
yes/no split behind each headline. For all judges together: Fleiss' kappa and the share of items they all agree on.
"""

from __future__ import annotations

import copy
import itertools
import json
from typing import Any

import pandas as pd

from . import classify
from .analyze import share_ci
from .util import DEFAULT_ROBUSTNESS, ORACLE_ROLES, Workspace, read_json, read_table, write_json
from .validate import kappa

def _norm(s):
    """Labels as comparable text; numeric degrees (2 or 2.0) become "2"."""
    try:
        return s.astype(float).astype(int).astype(str)
    except (TypeError, ValueError):
        return s.astype(str)


FIELD = {"roles_work": "label", "response": "aleatoric_degree", "uptake": "uptake"}
BINARY_LABEL = {"roles_work": "oracle vs not", "response": "decision point vs not", "uptake": "accept vs not"}


class _TagWS(Workspace):
    """Same workspace and judge cache; labels and call log of one robustness judge go to data/robust/<tag>."""

    def __init__(self, base: Workspace, tag: str):
        super().__init__(base.root)
        self.data = base.data / "robust" / tag
        self.cache = base.cache
        self.ledger = self.data / "judge_ledger.jsonl"
        self.data.mkdir(parents=True, exist_ok=True)


def settings(cfg: dict[str, Any]) -> dict[str, Any]:
    return cfg.get("robustness") or DEFAULT_ROBUSTNESS


def sample(ws: Workspace, cfg: dict[str, Any]) -> dict[str, list[str]]:
    f = ws.data / "robust" / "sample.json"
    if f.is_file():
        return read_json(f)
    r = settings(cfg)
    p = read_table(ws.data / "prompts.jsonl")
    up = read_table(ws.data / "labels_uptake.jsonl")
    if p.empty or up.empty:
        raise RuntimeError("run the main classification first (`blindspotter classify --go`)")
    seed = int(r["seed"])
    rep = p[p["has_reply"] == True]  # noqa: E712
    up = up[up["coded"] == True]  # noqa: E712
    out = {"roles_work": p.sample(min(len(p), int(r["n_prompts"])), random_state=seed)["prompt_id"].tolist(),
           "response": rep.sample(min(len(rep), int(r["n_replies"])), random_state=seed)["prompt_id"].tolist(),
           "uptake": up.sample(min(len(up), int(r["n_uptake"])), random_state=seed)["prompt_id"].tolist()}
    write_json(f, out)
    return out


def run(ws: Workspace, cfg: dict[str, Any], go: bool, max_calls: int | None = None) -> dict[str, Any]:
    ids = sample(ws, cfg)
    prompts = read_table(ws.data / "prompts.jsonl")
    resp = read_table(ws.data / "labels_response.jsonl")
    dp = classify.decision_points(prompts, resp, int(cfg["analysis"]["decision_min_degree"]))
    items = {"roles_work": prompts[prompts["prompt_id"].isin(ids["roles_work"])].to_dict("records"),
             "response": prompts[prompts["prompt_id"].isin(ids["response"])].to_dict("records"),
             "uptake": dp[dp["prompt_id"].isin(ids["uptake"])].to_dict("records")}
    plan: dict[str, Any] = {}
    main = (cfg["judge"].get("backend"), cfg["judge"].get("model") or "", cfg["judge"].get("fingerprint_suffix", ""))
    for spec in settings(cfg)["judges"]:
        c = copy.deepcopy(cfg)
        c["judge"].update({k: v for k, v in spec.items() if k != "tag"})
        same = (c["judge"].get("backend"), c["judge"].get("model") or "", c["judge"].get("fingerprint_suffix", ""))
        if same == main:
            # same model and cache key as the main run: it would only return the main run's own answers
            plan[spec["tag"]] = {"skipped": "same model as the main run; give it a fingerprint_suffix to rerun it"}
            continue
        r = classify.Run(_TagWS(ws, spec["tag"]), c, go, max_calls=max_calls)
        plan[spec["tag"]] = {}
        for name, its in items.items():
            res = r.judge(name, its)
            plan[spec["tag"]][name] = res if isinstance(res, dict) else {"items": int(len(res)), "coded": int(res["coded"].sum()) if len(res) else 0}
    return plan


def _binary(name: str, s: pd.Series) -> pd.Series:
    if name == "roles_work":
        return s.isin(ORACLE_ROLES)
    if name == "response":
        return s.astype(float).astype(int) >= 2
    return s == "accept"


def _fleiss(t: pd.DataFrame) -> float | None:
    if t.empty or t.shape[1] < 2:
        return None
    n = t.shape[1]
    counts = t.apply(lambda r: r.value_counts(), axis=1).fillna(0)
    p_j = counts.sum() / (len(t) * n)
    P_i = ((counts ** 2).sum(axis=1) - n) / (n * (n - 1))
    pe = float((p_j ** 2).sum())
    return None if pe == 1 else float((P_i.mean() - pe) / (1 - pe))


def analyse(ws: Workspace, cfg: dict[str, Any]) -> dict[str, Any]:
    f = ws.data / "robust" / "sample.json"
    if not f.is_file():
        return {}
    ids = read_json(f)
    B, seed = int(cfg["analysis"]["bootstrap"]), int(cfg["analysis"]["seed"])
    sessions = read_table(ws.data / "prompts.jsonl")[["prompt_id", "session"]]
    res: dict[str, Any] = {}
    for name, field in FIELD.items():
        J: dict[str, pd.DataFrame] = {}
        for tag, path in [("main", ws.data / f"labels_{name}.jsonl")] + [
                (s["tag"], ws.data / "robust" / s["tag"] / f"labels_{name}.jsonl") for s in settings(cfg)["judges"]]:
            d = read_table(path)
            if not d.empty and field in d:
                J[tag] = d[(d["coded"] == True) & d["prompt_id"].isin(ids[name])]  # noqa: E712
        if len(J) < 2:
            continue
        r: dict[str, Any] = {"judges": {k: int(len(v)) for k, v in J.items()}, "pairs": [], "headline": {}}
        for a, b in itertools.combinations(J, 2):
            m = J[a][["prompt_id", field]].merge(J[b][["prompt_id", field]], on="prompt_id", suffixes=("_a", "_b"))
            if m.empty:
                continue
            xa, xb = _norm(m[f"{field}_a"]), _norm(m[f"{field}_b"])
            ba, bb = _binary(name, m[f"{field}_a"]).astype(str), _binary(name, m[f"{field}_b"]).astype(str)
            r["pairs"].append({"a": a, "b": b, "n": int(len(m)), "agreement": float((xa.values == xb.values).mean()),
                               "kappa": kappa(xa, xb), "binary_kappa": kappa(ba, bb)})
        t = None
        for k, d in J.items():
            col = d[["prompt_id", field]].rename(columns={field: k})
            t = col if t is None else t.merge(col, on="prompt_id")
        if t is not None and not t.empty:
            t = t.set_index("prompt_id")
            full, bins = t.apply(_norm), t.apply(lambda c: _binary(name, c)).astype(str)
            r["all"] = {"coders": list(t.columns), "n": int(len(t)), "fleiss": _fleiss(full), "fleiss_binary": _fleiss(bins),
                        "unanimous": float((full.nunique(axis=1) == 1).mean())}
        for k, d in J.items():
            d = d.merge(sessions, on="prompt_id", how="left")
            if name == "roles_work":
                q = d[d["label"] != "Other"].assign(x=lambda x: x["label"].isin(ORACLE_ROLES))
                r["headline"][k] = share_ci(q, "x", B, seed)
            elif name == "response":
                r["headline"][k] = share_ci(d.assign(x=d["aleatoric_degree"].astype(float) >= 2), "x", B, seed)
            else:
                q = d[~d["uptake"].isin(["unrelated", "confused"])].assign(x=lambda x: x["uptake"] == "accept")
                r["headline"][k] = share_ci(q, "x", B, seed)
        res[name] = r
    write_json(ws.reports / "robustness.json", res)
    return res
