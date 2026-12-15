# BlindSpotter

> **Experimental prototype, version 0.1.** An AI model labels your messages, and those labels have not been checked against human coding. Commands and output may change. Read the numbers as a starting point for reflection, not as a reliable measurement.

See how you use AI assistants. The tool reports:

- how often you hand them the judgment ("is this good?", "what should I do?", "write it for me");
- whether that share drifts over time, and whether newer models explain the drift;
- what you do with their recommendations;
- how far all this is from what you thought.

It reads your own history on your own machine: Claude Code, OpenAI Codex, and ChatGPT or claude.ai data exports.
A model of your choice classifies the prompts. It sees your prompts and the AI's replies, nothing else, and only after you say go.

The measures come from Cheng et al., "LLMs as Oracles: How Users Turn To LLMs for Subjective Personal Questions"
(arXiv 2609.14849). The paper found that people under-report how often they use AI as an oracle. The tool adds
two measures the paper does not have:

- **uptake:** whether you accept, check, change or challenge a recommendation;
- **reversal:** whether you later undo a recommendation you went along with.

## Install

    pip install git+https://github.com/bhanneke/BlindSpotter            # Python 3.11+
    pip install "blindspotter[anthropic] @ git+https://github.com/bhanneke/BlindSpotter"   # for the Anthropic API judge

The first classification downloads the paper's two judge rubrics from the authors' release (osf.io/8k6xg, about
20 MB, once). `blindspotter rubrics` does it up front. The project page is https://bhanneke.github.io/BlindSpotter/.

Runs on macOS, Linux and Windows with Python 3.11 to 3.13. GitHub Actions runs the tests on all nine combinations.
On Windows, BlindSpotter finds Claude Code's files in `%USERPROFILE%\.claude` (that is what `~/.claude` means
there), and `backup setup` creates a daily Task Scheduler task instead of a macOS LaunchAgent. In
`settings.toml`, write Windows paths with forward slashes (`C:/Users/you/.claude`) or in single quotes.

## Use

    blindspotter predict          # 1. four guesses about yourself, recorded before you see any number
    blindspotter data             # 2. collect your prompts (free, nothing leaves your machine)
    blindspotter plan             # 3. what classification would send: calls, items, tokens (free)
    blindspotter classify --go    # 4. classify (asks before sending; --limit 20 for a pilot)
    blindspotter report           # 5. open ~/.blindspotter/reports/report.html

Each month after that:

    blindspotter check --go       # new prompts only, then report; old answers are cached, so you never pay twice

The report compares the last 30 days with everything before, and the current check with the last one.

To trust the numbers, code a blind sample yourself:

    blindspotter validate         # a local page at http://127.0.0.1:8813; each click is saved
    blindspotter validate --score # Cohen's kappa between you and the judge

To see whether the numbers depend on the model that coded them, recode random samples with other judges:

    blindspotter robustness       # plan: calls per judge, nothing sent
    blindspotter robustness --go  # recode, then a "Robustness of the coding" section in the report

The default judges, set under `[robustness]` in `settings.toml`, are a rerun of the main model with another batch
seed (does the judge agree with itself?) and Sonnet. Any backend works, including OpenAI or OpenRouter models from
other model families. The report gives:
- agreement and Cohen's kappa for each pair of judges, on the full label and on the yes/no split behind each
  headline;
- Fleiss' kappa across all judges;
- each judge's oracle share and unchecked acceptance on the same sample.

## How it works

BlindSpotter is a four-stage pipeline. Every number in the report comes out of it.

1. **Data** (`data.py`, `sources.py`). Reads Claude Code transcripts and prompt history, Codex sessions, and ChatGPT
   or claude.ai exports. It keeps only prompts you typed. Automated runs, sub-agent sessions, tool output, slash
   commands and injected context are dropped, and `data/data_report.json` counts each dropped entry by reason. For
   ChatGPT it follows the branch you last saw, so regenerated answers do not count twice.
2. **Classification** (`classify.py`, `judges.py`, `backends.py`). A model labels:
   - each prompt, with the paper's role rubric;
   - each assistant reply, with the paper's response rubric;
   - your next message after a recommendation, with the uptake rubric;
   - later messages, with the reversal rubric.

   Answers are cached under a fingerprint of rubric, model and item, so a rerun gives the same labels and a repeat
   check pays only for new prompts. Every call is logged with its cost in `data/judge_ledger.jsonl`.
3. **Analysis** (`analyze.py`):
   - shares with 95% intervals from resampling whole sessions;
   - monthly trends from a linear probability model with project and tool fixed effects, standard errors clustered
     by session;
   - the same trend with model fixed effects (the within-model trend);
   - the last 30 days against everything before.
4. **Report** (`report.py`). One HTML page with figures and your predictions next to the results. A dated copy of
   the numbers is kept for the next check.

The project page (https://bhanneke.github.io/BlindSpotter/) walks through the process and shows example output, with notes on how to read each chart.

## Build a long history

Drift only shows over months, and the history you need tends to vanish. Claude Code deletes a conversation after 30 days
by default and keeps only the prompts you typed. Without the AI's replies, uptake and the model test cannot cover those
months; the example output on the project page shows such a gap. What to do, in this order:

1. **Stop the loss today.** Run `blindspotter backup setup`: it raises Claude Code's retention, copies every
   session, and offers a daily copy job (details below).
2. **Recover what is still there.** Your typed Claude Code prompts survive in `~/.claude/history.jsonl` after the
   transcripts are gone, and BlindSpotter reads them for the oracle share. If a machine backup (Time Machine or
   similar) still holds older copies of `~/.claude/projects/`, restore those folders into
   `~/.blindspotter/backup/claude/projects/`. The next `blindspotter data` reads them next to the live ones and drops
   duplicates.
3. **Export your chat apps.** A data export holds every conversation you have not deleted, often years of history.
   For most people that is the longest series they have.
4. **Check your coverage.** The report ends with prompts per month and how many still have the reply. Read trends
   only over months that are covered.
5. **Come back monthly** with `blindspotter check --go`.

Where each tool keeps your history:

| Tool | Where history lives | What happens to it |
|---|---|---|
| Claude Code | `~/.claude/projects/*.jsonl` | Deleted after `cleanupPeriodDays`, which defaults to **30 days**. Only your typed prompts survive in `~/.claude/history.jsonl`, without replies or the model name. |
| Codex | `~/.codex/sessions/` | Kept until you delete it. |
| ChatGPT, claude.ai | Online | Only a data export brings it to your machine. |

    blindspotter backup setup     # raises Claude Code's retention to 10 years (keeps a copy of settings.json),
                                  # copies all sessions into ~/.blindspotter/backup, and offers a daily copy job
                                  # (a LaunchAgent on macOS; a crontab line elsewhere)
    blindspotter backup status    # what is kept where

The backup skips sessions that hold only automated calls (`claude -p`, the SDK), because the analysis leaves them
out. It never deletes anything. A session that disappears from `~/.claude` stays in the backup, and the
analysis reads both.

For ChatGPT, use Settings → Data controls → Export data. For claude.ai, use Settings → Privacy → Export data.
Drop each export `.zip` into `~/.blindspotter/exports/`. Monthly is enough.

## Who sees your prompts

`data`, `plan`, `report`, `validate` and `backup` run locally. `classify` sends prompt texts, with the end of the
assistant's preceding reply as context, to the judge set in `~/.blindspotter/settings.toml`:

| `backend` | Needs | Note |
|---|---|---|
| `claude-cli` (default) | a logged-in Claude Code | runs `claude -p` with no tools and no saved session; counts against your plan |
| `anthropic` | `ANTHROPIC_API_KEY` or `ant auth login` | default model `claude-haiku-5-5` |
| `openai` | `OPENAI_API_KEY` | set `model` |
| `openrouter` | `OPENROUTER_API_KEY` | set `model` (any model OpenRouter lists) |

Your ChatGPT history goes to whichever judge you pick. Choose a provider you are comfortable sending it to.

## What the report shows

- **Oracle share:** of your prompts that ask the AI to take a role in a judgment, the share that ask it to settle
  the judgment, against the share that ask for material you judge yourself. The paper's eight roles come in four
  pairs:

  | The AI settles it | You settle it |
  |---|---|
  | Interpreter | Contextualizer |
  | Evaluator | Deliberator |
  | Decision-maker | Strategist |
  | Ghost-writer | Editor |

- **Drift:** the monthly trend, with project and tool held fixed.
- **Model or you:** the trend within the same model. A rise there is your drift, not a better model.
- **Uptake:**
  - Unchecked acceptance of the AI's recommendations.
  - Pushback after you ask for a verdict.
  - How often you change a draft the AI wrote.
- **Reversal:** the share of recommendations you went along with and undid within 14 days. This is a proxy for
  decision quality, and a lower bound.
- **Your predictions against all of the above.**

## Limits

- A model codes the prompts, and the labels carry its errors. Run `validate` before trusting a number.
- The paper wrote the role rubric for personal questions. Work prompts use the rubric with three marked additions
  (`src/blindspotter/rubrics/ATTRIBUTION.md`).
- Reversal detection uses English correction words to pick candidates.

## Credits and license

BlindSpotter is MIT-licensed (`LICENSE`). It was inspired by and builds on:

1. Cheng, M., Ibrahim, L., Liu, G., Lam, M. S., Padmakumar, V., Madibekov, N., Yang, D., & Jurafsky, D. (2026).
   LLMs as Oracles: How Users Turn To LLMs for Subjective Personal Questions. arXiv:2609.14849.
2. The authors' code, data and judge prompts: https://osf.io/8k6xg.
3. Cohen, J. (1960). A coefficient of agreement for nominal scales. *Educational and Psychological Measurement*,
   20(1), 37–46. https://doi.org/10.1177/001316446002000104

The paper's two judge rubrics are not part of this repository and not covered by its license. BlindSpotter
downloads them from the authors' release on first use and checks them against a fingerprint
(`src/blindspotter/osf.py`). BlindSpotter is an independent tool; the paper's authors did not build or review it.
