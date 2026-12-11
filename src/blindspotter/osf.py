"""The paper's two judge rubrics, fetched from the authors' own release instead of shipped with this tool.

The role rubric (v2.3) and the response rubric are the authors' text. Their release on the Open Science Framework
(https://osf.io/8k6xg) carries no license file, so BlindSpotter does not redistribute them: on first use it downloads
the release, reads the two prompt strings out of the authors' Python files as text (nothing in the download is
run), checks each against the fingerprint below and keeps them in <workspace>/rubrics. If the authors ever change
the files, the fingerprints stop matching and BlindSpotter says so instead of using a different rubric.

Set BLINDSPOTTER_OSF_ZIP to a local copy of the release zip to work offline.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import urllib.request
import zipfile
from pathlib import Path

from .util import DEFAULT_DIR

OSF_ZIP_URL = "https://osf.io/download/86mkp/"  # llm_as_oracle_supplementary.zip, project osf.io/8k6xg
FILES = {
    "roles_paper_v2.3.txt": ("LLM_scripts/score_roles_in_user_prompts.py", r'SYSTEM_PROMPT = """(.*?)"""',
                             "4ab66f64a350f26336b3a61b93c0162da3597dcc6ef8a81f9fb6f5595ce3f4fc"),
    "response_oracularity_verbatim.txt": ("LLM_scripts/score_oracularity_model_responses.py", r'JUDGE_SYSTEM = r"""(.*?)"""',
                                          "febbc6e814aa3bf7c88fe32790fc0a6c196ae20016445a050fc8f4fdb55eab8b"),
}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def cache_dir() -> Path:
    return Path(os.environ.get("BLINDSPOTTER_RUBRIC_DIR", DEFAULT_DIR / "rubrics")).expanduser()


def _zip_bytes() -> bytes:
    local = os.environ.get("BLINDSPOTTER_OSF_ZIP")
    if local:
        return Path(local).expanduser().read_bytes()
    print("Downloading the paper's judge rubrics from osf.io/8k6xg (once, about 20 MB) ...")
    req = urllib.request.Request(OSF_ZIP_URL, headers={"User-Agent": "blindspotter"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def rubrics() -> dict[str, str]:
    """name -> verified text; downloads once, then reads the cache."""
    d = cache_dir()
    out = {}
    for name, (_, _, digest) in FILES.items():
        f = d / name
        if f.is_file() and _sha(f.read_text(encoding="utf-8")) == digest:
            out[name] = f.read_text(encoding="utf-8")
    if len(out) == len(FILES):
        return out
    with zipfile.ZipFile(io.BytesIO(_zip_bytes())) as z:
        names = z.namelist()
        for name, (member, pattern, digest) in FILES.items():
            path = next((n for n in names if n.endswith(member)), None)
            if path is None:
                raise RuntimeError(f"the OSF release no longer contains {member}")
            m = re.search(pattern, z.read(path).decode("utf-8"), re.S)
            if not m or _sha(m.group(1)) != digest:
                raise RuntimeError(f"{member} in the OSF release differs from the version BlindSpotter was built on; "
                                   "check https://osf.io/8k6xg and update blindspotter")
            out[name] = m.group(1)
    d.mkdir(parents=True, exist_ok=True)
    for name, text in out.items():
        (d / name).write_text(text, encoding="utf-8")
    return out
