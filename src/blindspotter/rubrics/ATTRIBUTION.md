# Rubrics: sources and changes

- **The paper's rubrics are not in this repository.** The role rubric (v2.3) and the response rubric are the judge
  instructions of Cheng, Ibrahim, Liu, Lam, Padmakumar, Madibekov, Yang and Jurafsky, "LLMs as Oracles: How Users
  Turn To LLMs for Subjective Personal Questions" (arXiv 2609.14849). Their release at https://osf.io/8k6xg carries no
  license file. On first use, `osf.py` downloads that release and reads the two prompt strings out of
  `score_roles_in_user_prompts.py` (PROMPT_VERSION v2.3) and `score_oracularity_model_responses.py` as text; nothing
  in the download runs. It checks each prompt against a SHA-256 fingerprint and caches it in `~/.blindspotter/rubrics`.
- `judges.py` builds the `roles_work` rubric from v2.3 with three marked additions and changes nothing else:
  (1) Person A's own work counts as "self"; (2) a work instruction is Other unless it asks the assistant to settle a
  judgment or a choice; (3) work examples. It also drops the rewrite request (better_response) from the response rubric.
  Tests check that both are the original plus exactly these changes.
- `uptake.txt` and `reversal.txt` are BlindSpotter's own extensions: what the user's next message does with a
  recommendation, and whether a later message reverses it. They are covered by the repository's MIT License.
