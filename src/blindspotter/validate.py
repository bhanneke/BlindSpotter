"""Validation: a blind, stratified sample you code yourself, and Cohen's kappa against the judge.

The sample is stratified by the judge's label so rare roles are checked too; the files never show the judge's
labels and the order is shuffled, so the sample does not reveal the shares.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from .util import ORACLE_ROLES, Workspace, read_table, write_json


def _strata(df: pd.DataFrame, col: str, n: int, seed: int) -> pd.DataFrame:
    groups = list(df.groupby(col))
    per = max(1, n // max(1, len(groups)))
    out = pd.concat([g.sample(min(len(g), per), random_state=seed) for _, g in groups])
    if len(out) < n:
        rest = df.drop(out.index)
        out = pd.concat([out, rest.sample(min(len(rest), n - len(out)), random_state=seed)])
    return out.sample(frac=1, random_state=seed)


def sample(ws: Workspace, n: int = 120, seed: int = 2026) -> list[str]:
    p = read_table(ws.data / "prompts.jsonl")
    lab = read_table(ws.data / "labels_roles_work.jsonl")
    if p.empty or lab.empty:
        raise RuntimeError("classify first: the sample is stratified by the judge's labels")
    made = []
    if not (ws.validation / "roles_sample.csv").is_file():
        s = _strata(p.merge(lab[lab["coded"] == True][["prompt_id", "label"]], on="prompt_id"), "label", n, seed)  # noqa: E712
        pd.DataFrame({"prompt_id": s["prompt_id"], "earlier_prompt": s["prev_text"].str[:600],
                      "earlier_reply_end": s["prev_reply"].str[-800:], "message": s["text"].str[:3000],
                      "your_role": "", "your_aleatoric_0_1": "", "note": ""}).to_csv(ws.validation / "roles_sample.csv", index=False)
        made.append("roles_sample.csv")
    u = read_table(ws.data / "labels_uptake.jsonl")
    if not u.empty and not (ws.validation / "uptake_sample.csv").is_file():
        u = u[u["coded"] == True].merge(p[["prompt_id", "reply_text"]], on="prompt_id").merge(  # noqa: E712
            p[["prompt_id", "text"]].rename(columns={"prompt_id": "next_prompt_id", "text": "next_text"}), on="next_prompt_id")
        su = _strata(u, "uptake", n, seed)
        pd.DataFrame({"prompt_id": su["prompt_id"], "assistant_reply_end": su["reply_text"].str[-1500:],
                      "your_next_message": su["next_text"].str[:1500], "your_uptake": "", "note": ""}
                     ).to_csv(ws.validation / "uptake_sample.csv", index=False)
        made.append("uptake_sample.csv")
    return made


def kappa(a: pd.Series, b: pd.Series) -> float | None:
    if len(a) == 0:
        return None
    cats = sorted(set(a) | set(b))
    po = float((a.to_numpy() == b.to_numpy()).mean())
    pe = sum(float((a == c).mean()) * float((b == c).mean()) for c in cats)
    return None if pe == 1 else (po - pe) / (1 - pe)


def score(ws: Workspace) -> dict[str, Any]:
    res: dict[str, Any] = {}
    for file, judge, your, theirs in (("roles_sample.csv", "roles_work", "your_role", "label"),
                                      ("roles_sample.csv", "roles_work", "your_aleatoric_0_1", "aleatoric"),
                                      ("uptake_sample.csv", "uptake", "your_uptake", "uptake")):
        f = ws.validation / file
        lab = read_table(ws.data / f"labels_{judge}.jsonl")
        if not f.is_file() or lab.empty:
            continue
        h = pd.read_csv(f, dtype=str).fillna("")
        h = h[h[your].str.strip() != ""]
        d = h.merge(lab[lab["coded"] == True][["prompt_id", theirs]], on="prompt_id")  # noqa: E712
        if d.empty:
            continue
        a = d[your].str.strip()
        b = d[theirs].astype(str)
        if theirs == "aleatoric":
            a, b = a.astype(float).astype(int).astype(str), d[theirs].astype(float).astype(int).astype(str)
        r = {"n": int(len(d)), "agreement": float((a.values == b.values).mean()), "kappa": kappa(a, b)}
        if theirs == "label":
            r["oracle_kappa"] = kappa(a.isin(ORACLE_ROLES).astype(str), b.isin(ORACLE_ROLES).astype(str))
        res[f"{judge}:{your}"] = r
    write_json(ws.validation / "scores.json", res)
    return res
