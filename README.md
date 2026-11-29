# Judging Found Controls

Validates that each control extracted from a policy document is actually grounded in the source text, returning a machine-readable verdict per control.

## How to run

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-your-key-here
python agent.py --controls samples/sample_controls.json --policy your_policy.pdf
```

## What it does

For each caller-supplied control, the agent re-reads the source policy text and returns a verdict (`found: yes/no`), the page number, and the verbatim paragraph that supports (or fails to support) the control. Auditors must review the source evidence for both positive and negative draft results.

Steps:
1. Loads caller JSON using this agent's control contract (array of objects with unique `id` values) and the source policy PDF
2. Pages through the PDF using `pdfplumber`, inserting `--- PAGE <n> ---` markers
3. For each control, calls Claude with the full paged policy text and the control JSON
4. Parses the returned JSON verdict and assembles a result object
5. Writes all verdicts to `judge_verdicts.json`

## Input / output

- **Input:**
  - `--controls`: JSON file (array of control objects using this agent's `id` contract) — see `samples/sample_controls.json`
  - `--policy`: source policy PDF
- **Output:** `judge_verdicts.json` — array with `control_id`, `found` (`yes`/`no`/`error`), `page_no`, `paragraph`

See `samples/sample_verdicts.json` for an example output.

## Prerequisites

- Python: TODO(owner): state the supported Python version. CI runs on Python 3.11 (`.github/workflows/ci.yml`).
- An Anthropic API key in the environment variable `ANTHROPIC_API_KEY`. Never hard-code it.

## Model & data residency

- Model: Anthropic Claude through the Anthropic API, `claude-sonnet-4-6`, set as `MODEL` in `agent.py`. Open PR #3 proposes making the provider configurable; update this section if it is merged.
- Data sent to the model: the full extracted text of the policy PDF and the control JSON, once per control.
- TODO(owner): state where this data is processed and retained (Anthropic API region and data-retention terms), and whether an EU-hosted or local model option is supported.

## Guardrails

- `agent.py` runs no shell commands and contains none of the commands prohibited by SAAF `regulatory/guardrails/allowed-commands.md` (`rm`, `sudo`, `curl`, `wget`, `ssh`, `scp`, `chmod`, `chown`, `cron`, runtime `pip install`). Dependencies are installed once from `requirements.txt`.

## Limitations & human review

- Verdicts are a triage aid, not an audit conclusion. An auditor must review the output before relying on it, including a sample of `found: yes` verdicts, not only the `found: no` items.
- There is no partial verdict: a partly supported control is returned as `found: no` with the closest passage quoted.
- Text extraction uses `pdfplumber`; scanned (image-only) PDFs yield no text. TODO(owner): confirm and list any other known limitations.
- See [`AUDIT-CRITERIA.md`](AUDIT-CRITERIA.md) for the criteria this agent is judged against.

## License & contact

- License: TODO(owner): licence to be decided by Stichting SAAF.
- Maintainer / contact: TODO(owner): name the maintainer and a contact channel.

## Related plan

[Plan: Judging Found Controls](https://github.com/SAAF-Project/SAAF-Project/blob/main/plans/hackathon-4/rohan-sobha-judging-found-controls.md)

## Part of SAAF Project

[saaf-portal.vercel.app](https://saaf-portal.vercel.app)

## Current evidence and limits

The manifest is descriptive and explicitly `confirmed: false`; an accepted owner
and licence are still unresolved. [AUDIT-CRITERIA.md](AUDIT-CRITERIA.md) replaces
placeholder criteria with executable checks and separate unassessed model-quality
requirements. A positive result is a draft: auditors must review **yes and no**
results. The code checks quote occurrence in extracted text, not the cited page,
normative interpretation, document authenticity or operating effectiveness.

Python 3.11/3.12 CI uses fresh installs, direct runtime pins and the full resolved
`constraints-ci.txt`. It has read-only permissions, fixed Actions and no persisted
checkout credential. No API secret or provider call is required for tests. The
old failing job depended on a cached `.venv` being present; each new job installs
its own environment. No automatic PR-comment write is performed.

```bash
python -m pip install -r requirements.txt -r requirements-dev.txt -c constraints-ci.txt
python -m pip check
python -m unittest discover -s tests -p test_contract.py -v
python tests/create_sample_pdf.py
python tests/run_agent_mocked.py
python tests/validate_output.py
python tests/test_error_handling.py
```

This runs fourteen unittest methods with negative cases, then the existing actual-PDF
and mocked-model CLI smoke checks. Generated files stay ignored; use only synthetic
data. Runtime `main()`/CLI returns 0 for completed structurally valid proposals and
2 for an incomplete assessment. Invalid input leaves old output untouched; check
the exit code and do not mistake old files for new evidence. Provider failure
marks remaining controls unassessed without further requests. SDK retries are
disabled and timeout is 60 seconds. There is no automatic provider fallback.

Live use sends the full extracted policy and each control to Anthropic; approve
processing scope and spend separately. Prompt instructions are not anonymization
or a sandbox. The model's completion must be explicit, and its output cannot
replace a caller control ID. Errors do not echo raw provider/model text.

Output is a mutable local JSON file, not an audit log or signed human approval.
Source/version binding, authentication, retention/deletion, budget/input bounds
and live quality/injection testing remain open. Provider-extension PR #3 stays a
separate proposal; no personal fork or provider configuration was changed here.


## Handoff and complete-response follow-up

The current Policy-to-Controls-Extractor CLI emits segments, not controls. Its
inactive export model uses `control_id` and `source_anchors`; this consumer expects
`id` and describes a singular `source_anchor`. They are not a tested handoff.
`depends_on` is therefore empty. A future explicit adapter needs producer/consumer
revisions and a transfer test; this repair creates neither an adapter nor an
automatic field rename. Manual caller-supplied controls still use the existing
local contract. See [the producer](https://github.com/SAAF-Project/Policy-to-Controls-Extractor).

All returned content blocks must be text and together form exactly one complete
verdict. Previously a valid first block could hide extra text or a tool block;
that now becomes an error record with the original control ID and exit 2. Tests
include valid split JSON and contradictory/extra/tool blocks, with no provider
call. This does not establish page accuracy or the normative meaning of a quote.

Thank you for your contribution. In preparation for the SAAF symposium on
8 December 2026, this follow-up completes the response contract and clarifies
unproven agent dependencies. It was prepared without prior individual
coordination and preserves the original standards contribution in this PR and
Rohan Sobha's original implementation. The provider-extension contribution in
[PR #3](https://github.com/SAAF-Project/judging-found-controls/pull/3) remains a
separate proposal: its adapter must preserve completion status and all response
blocks before integration with these checks. Validation is the synthetic suite
above. Revert this follow-up commit, or the integration merge with its first
parent after review, to restore the prior behavior without deleting history;
that restoration also reintroduces the silent-discard defect. A complete backup
and restored-clone integrity check are recorded in the private quality-run dossier.
