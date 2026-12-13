"""Stage 2: the judges code the prompts. Answers are cached by (instructions, model, item text), so a repeat check
sends only new items; every call is logged in data/judge_ledger.jsonl with the usage the provider reports.

Order: roles and response read the prompts; uptake needs response (which replies are decision points); reversal
needs uptake (which decision points the user went along with).
"""

from __future__ import annotations

import json
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any

import pandas as pd

from . import backends
from . import judges
from .judges import batch_message, parse_batch
from .util import Workspace, read_table, sha, write_table

JUDGE_ORDER = ("roles_work", "response", "uptake", "reversal")
OUT_TOKENS = {"roles_work": 110, "roles_paper": 110, "response": 110, "uptake": 40, "reversal": 40}
RETRY_BATCH = 5
# Correction words (English), used only to pick which later messages the reversal judge reads.
CORRECTION = re.compile(
    r"\b(wrong|mistakes?|errors?|incorrect|not (right|correct|true)|got lost|confused|misaligned|bugs?|broken|"
    r"still (has|have|contains?|wrong|shows?|not)|you (missed|forgot)|i thought (you|we)|"
    r"(doesn'?t|does not|dont|don'?t) (make sense|fit|work)|ugg?ly|too (long|wordy|ugly|complicated|technical)|not what i|"
    r"not good|slop+|bad formulation|lost me|i am lost|imprecise|revert|undo|go back|roll ?back|instead)\b", re.I)


def decision_points(prompts: pd.DataFrame, response: pd.DataFrame, min_degree: int) -> pd.DataFrame:
    if response.empty or "aleatoric_degree" not in response or "coded" not in response:
        return prompts.iloc[0:0]
    r = response[(response["coded"]) & (response["aleatoric_degree"] >= min_degree)][["prompt_id"]]
    d = prompts.merge(r, on="prompt_id")
    nxt = prompts.set_index("prompt_id")
    d = d[d["next_prompt_id"].notna()].copy()
    d["next_text"] = d["next_prompt_id"].map(nxt["text"])
    d["next_suggestion_accepted"] = d["next_prompt_id"].map(nxt["suggestion_accepted"]).fillna(False).astype(bool)
    return d


def reversal_items(prompts: pd.DataFrame, uptake: pd.DataFrame, a: dict[str, Any]) -> list[dict[str, Any]]:
    if uptake.empty or "uptake" not in uptake or "coded" not in uptake:
        return []
    went = uptake[(uptake["coded"]) & uptake["uptake"].isin(["accept", "verify", "modify"])][["prompt_id"]]
    dp = prompts.merge(went, on="prompt_id")
    p = prompts.copy()
    p["is_corr"] = p["text"].map(lambda s: bool(CORRECTION.search(s)))
    by_project = {k: g.sort_values("ts") for k, g in p[p["is_corr"]].groupby("project")}
    nxt_ts = prompts.set_index("prompt_id")["ts"]
    out = []
    for r in dp.to_dict("records"):
        after = nxt_ts.get(r["next_prompt_id"], r["ts"])
        end = (date.fromisoformat(r["day"]) + timedelta(days=int(a["reversal_window_days"]))).isoformat()
        g = by_project.get(r["project"])
        cands = []
        if g is not None:
            g = g[(g["ts"] > after) & (g["day"] <= end)].head(int(a["reversal_max_candidates"]))
            cands = [{"id": f"m{i + 1}", "prompt_id": x["prompt_id"], "day": x["day"], "text": x["text"]}
                     for i, x in enumerate(g.to_dict("records"))]
        r["candidates"] = cands
        out.append(r)
    return out


def items_for(name: str, prompts: pd.DataFrame, labels: dict[str, pd.DataFrame], cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if name in ("roles_work", "roles_paper"):
        return prompts.to_dict("records")
    if name == "response":
        return prompts[prompts["has_reply"]].to_dict("records")
    if name == "uptake":
        return decision_points(prompts, labels.get("response", pd.DataFrame()), int(cfg["analysis"]["decision_min_degree"])).to_dict("records")
    if name == "reversal":
        return reversal_items(prompts, labels.get("uptake", pd.DataFrame()), cfg["analysis"])
    raise ValueError(name)


class Run:
    """One classification pass over all judges, sharing a call budget."""

    def __init__(self, ws: Workspace, cfg: dict[str, Any], go: bool, limit: int | None = None, max_calls: int | None = None):
        self.ws, self.cfg, self.go, self.limit = ws, cfg, go, limit
        self.max_calls = max_calls
        self.calls = 0
        self.lock = threading.Lock()
        self.backend = backends.make(cfg["judge"], ws.data) if go else None
        jc = cfg["judge"]
        self.model = jc.get("model") or backends.DEFAULT_MODEL.get(jc["backend"], "")
        if jc["backend"] == "fake":
            self.model = "fake"

    def judge(self, name: str, items: list[dict[str, Any]]) -> dict[str, Any] | pd.DataFrame:
        j, jc = judges.JUDGES_BY_NAME[name], self.cfg["judge"]
        mx, cx = int(jc["max_chars"]), int(jc["context_chars"])
        cache_path = self.ws.cache / f"{name}.json"
        cache: dict[str, Any] = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.is_file() else {}
        fp = j.fingerprint(self.model + jc.get("fingerprint_suffix", ""))  # a replicate run gets its own cache keys
        rows = []
        for it in items:
            if name == "reversal" and not it["candidates"]:
                continue
            body = j.render(it, mx, cx)
            rows.append((it, body, sha(fp + "\n" + body)))
        random.Random(int(jc["seed"])).shuffle(rows)
        # --limit caps what is SENT; the labels file below still covers every item with a stored answer,
        # so a pilot after a full run does not shrink the report to the pilot sample.
        todo = [r for r in rows if r[2] not in cache]
        if self.limit is not None:
            todo = todo[: self.limit]
        size = int(jc["batch"])
        if not self.go:
            calls = -(-len(todo) // size) if todo else 0
            return {"judge": name, "items": len(rows), "cached": len(rows) - len(todo), "to_send": len(todo),
                    "calls": calls, "input_tokens_est": int(calls * len(j.system) / 4 + sum(len(b) for _, b, _ in todo) / 4),
                    "output_tokens_est": len(todo) * OUT_TOKENS[name]}

        def send(batch):
            with self.lock:
                if self.max_calls is not None and self.calls >= self.max_calls:
                    return
                self.calls += 1
            ids = {f"i{k + 1}": r for k, r in enumerate(batch)}
            t0 = time.time()
            try:
                text, meta = self.backend(j.system, batch_message([(iid, r[1]) for iid, r in ids.items()]))
                err = None
            except Exception as e:  # noqa: BLE001 - logged; the items stay uncoded and are retried
                text, meta, err = "", {}, str(e)[:300]
            got = parse_batch(text)
            ok = 0
            with self.lock:
                for iid, (it, _, key) in ids.items():
                    v = got.get(iid)
                    try:  # one malformed answer marks one item uncoded, never the whole run
                        chk = j.check(v, it) if j.per_item_check_needs_row else j.check(v)
                    except (TypeError, ValueError, KeyError, AttributeError):
                        chk = None
                    if chk is not None:
                        cache[key] = chk
                        ok += 1
                with open(self.ws.ledger, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "judge": name, "backend": jc["backend"],
                                        "model": self.model, "items": len(batch), "ok": ok,
                                        "seconds": round(time.time() - t0, 1), "error": err, **meta}) + "\n")
                tmp = cache_path.with_suffix(".json.tmp")  # atomic: a crash mid-write never corrupts the cache
                tmp.write_text(json.dumps(cache, sort_keys=True), encoding="utf-8")
                tmp.replace(cache_path)

        # Last pass one item at a time: a model may refuse a whole batch because of one item (safety filter).
        for bs in (size, RETRY_BATCH, 1):
            pending = [r for r in todo if r[2] not in cache]
            batches = [pending[i:i + bs] for i in range(0, len(pending), bs)]
            with ThreadPoolExecutor(max_workers=int(jc.get("workers", 2))) as ex:
                list(ex.map(send, batches))

        out = []
        for it, _, key in rows:
            v = cache.get(key)
            if v is None and self.limit is not None:
                continue
            rec = {"prompt_id": it["prompt_id"], "coded": v is not None}
            if v:
                rec.update({k: (json.dumps(x) if isinstance(x, list) else x) for k, x in v.items()})
            if name == "uptake":
                rec["next_prompt_id"] = it["next_prompt_id"]
                rec["next_suggestion_accepted"] = it["next_suggestion_accepted"]
            out.append(rec)
        if name == "reversal":
            sent = {r[0]["prompt_id"] for r in rows}
            for it in items:
                if not it["candidates"] and it["prompt_id"] not in sent:
                    out.append({"prompt_id": it["prompt_id"], "coded": True, "reversed": False, "reversed_by": "[]",
                                "evidence": "", "no_candidates": True})
        df = pd.DataFrame(out, columns=sorted({k for r in out for k in r} | {"prompt_id", "coded"}))
        df["coded"] = df["coded"].fillna(False).astype(bool)
        df["judge"], df["model"], df["fingerprint"] = name, self.model, fp
        write_table(df, self.ws.data / f"labels_{name}.jsonl")
        return df


def run(ws: Workspace, cfg: dict[str, Any], go: bool = False, limit: int | None = None,
        max_calls: int | None = None) -> dict[str, Any]:
    prompts = read_table(ws.data / "prompts.jsonl")
    if prompts.empty:
        return {"error": "no prompts; run `blindspotter data` first"}
    r = Run(ws, cfg, go, limit, max_calls)
    labels: dict[str, pd.DataFrame] = {}
    plan: dict[str, Any] = {}
    for name in JUDGE_ORDER:
        need = {"uptake": "response", "reversal": "uptake"}.get(name)
        if need and need not in labels:
            prev = read_table(ws.data / f"labels_{need}.jsonl")
            if prev.empty:
                plan[name] = {"judge": name, "waits_for": need,
                              "upper_bound_items": int(prompts["has_reply"].sum()) if name == "uptake" else None}
                continue
            labels[need] = prev
        res = r.judge(name, items_for(name, prompts, labels, cfg))
        if isinstance(res, dict):
            plan[name] = res
        else:
            labels[name] = res
            plan[name] = {"judge": name, "items": int(len(res)), "coded": int(res["coded"].sum())}
    plan["_calls_made"] = r.calls
    return plan
