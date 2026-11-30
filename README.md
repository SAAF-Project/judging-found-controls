# Judging Found Controls

Validates that each control extracted from a policy document is actually grounded in the source text, returning a machine-readable verdict per control.

## How to run

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-your-key-here
python agent.py --controls samples/sample_controls.json --policy your_policy.pdf
```

Choose OpenAI or Ollama explicitly:

```bash
# OpenAI, using OPENAI_API_KEY
python agent.py --controls samples/sample_controls.json --policy your_policy.pdf \
  --provider openai --model gpt-4o-mini

# Ollama, with this model already available on the configured server
python agent.py --controls samples/sample_controls.json --policy your_policy.pdf \
  --provider ollama --model llama3.1
```

Set `--provider` or `AGENT_PROVIDER` to `anthropic`, `openai` or `ollama`.
Anthropic is the default. Model, API key and base URL can be set with
`--model`, `--api-key` and `--base-url` or the corresponding settings in
[`llm_providers.py`](llm_providers.py). Flags take precedence. Use environment
variables for credentials. Ollama requires a model and defaults to
`http://localhost:11434/v1`. Unset `OPENAI_CUSTOM_HEADERS` before selecting
Ollama so OpenAI headers cannot be sent to the Ollama server.

## What it does

For each caller-supplied control, the agent re-reads the source policy text and returns a verdict (`found: yes/no`), the page number, and the verbatim paragraph that supports (or fails to support) the control. Auditors must review the source evidence for both positive and negative draft results.

Steps:
1. Loads caller JSON using this agent's control contract (array of objects with unique `id` values) and the source policy PDF
2. Reads each physical PDF page with `pdfplumber`, retaining empty pages in the sequence
3. For each control, sends the configured provider the numbered page records and the control as JSON
4. Validates the JSON verdict and checks that its quotation occurs verbatim on the cited physical page
5. Writes all verdicts to `judge_verdicts.json`

## Input / output

- **Input:**
  - `--controls`: JSON file (array of control objects using this agent's `id` contract) — see `samples/sample_controls.json`
  - `--policy`: source policy PDF
- **Output:** `judge_verdicts.json` — array with `control_id`, `found` (`yes`/`no`/`error`), `page_no`, `paragraph`

See `samples/sample_verdicts.json` for an example output.

Page numbers are one-based positions in the PDF file. A positive verdict needs a
non-empty quotation on its cited page. A negative verdict with a close passage
uses the same quotation check. A negative verdict without a passage uses page 0
and an empty string. Text resembling a page marker inside the PDF remains text
on its original physical page.

Python callers can pass the result of `build_paged_policy_text()` directly to
`judge_control()`, or pass a sequence of page texts in physical order. The
builder result keeps its string display format. A caller who serializes that
display or constructs marker-delimited text needs to retain the original pages
separately for citation validation.

## Prerequisites

- Python 3.11 or 3.12 for the tested setup (`.github/workflows/ci.yml`).
- An API key in `ANTHROPIC_API_KEY` for Anthropic or `OPENAI_API_KEY` for OpenAI. Ollama uses its own endpoint and key settings.

## Model & data residency

- Models: `claude-sonnet-4-6` by default for Anthropic and `gpt-4o-mini` for OpenAI. Select an explicit model for Ollama. OpenAI-compatible endpoints must support Chat Completions with `max_tokens` and a completion status.
- Each request sends the full extracted text of the policy PDF and one control as JSON to the selected endpoint.
- TODO(owner): approve provider processing, retention, region and spend before live use. The Ollama endpoint can be local or remote depending on its configured base URL.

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
results. Physical-page and verbatim matching cover extracted PDF text. Reviewers
assess normative interpretation, document authenticity and operating effectiveness.

Python 3.11/3.12 CI uses fresh installs, direct runtime pins and the full resolved
`constraints-ci.txt`. It has read-only permissions, fixed Actions and no persisted
checkout credential. No API secret or provider call is required for tests. The
old failing job depended on a cached `.venv` being present; each new job installs
its own environment. No automatic PR-comment write is performed.

```bash
python -m pip install -r requirements.txt -r requirements-dev.txt -c constraints-ci.txt
python -m pip check
python -m unittest discover -s tests -p test_contract.py -v
python -m unittest discover -s tests -p test_providers.py -v
python tests/create_sample_pdf.py
python tests/run_agent_mocked.py
python tests/validate_output.py
python tests/test_error_handling.py
```

This runs the contract and provider SDK transport tests, then the existing
actual-PDF and mocked-model CLI smoke checks. Generated files stay ignored; use only synthetic
data. Runtime `main()`/CLI returns 0 for completed structurally valid proposals and
2 for an incomplete assessment. Invalid input leaves old output untouched; check
the exit code and do not mistake old files for new evidence. Provider failure
marks remaining controls unassessed without further requests. SDK retries are
disabled and timeout is 60 seconds. There is no automatic provider fallback.

The model's completion must be explicit. The response cannot replace a caller
control ID. Errors do not echo raw provider or model text. Anthropic needs an
`end_turn` with text blocks that together form one verdict. OpenAI and Ollama
need exactly one completed assistant choice with `finish_reason: stop`, text
content and no refusal, tool call, function call or audio output.

Output is a mutable local JSON file, not an audit log or signed human approval.
Source/version binding, authentication, retention/deletion, budget/input bounds
and live quality/injection testing remain open. The SDK tests use synthetic
responses over in-process transports. Endpoint operation and model quality have
not been assessed.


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
call. A real synthetic PDF with a printed marker and an empty intervening page
exercises physical-page binding. Assessing the meaning of a quote requires
separate review.

Thank you for your contribution. In preparation for the SAAF symposium on
8 December 2026, this follow-up completes the response contract and clarifies
unproven agent dependencies. It was prepared without prior individual
coordination and preserves the original standards contribution in this PR and
Rohan Sobha's original implementation. The provider-extension contribution in
[PR #3](https://github.com/SAAF-Project/judging-found-controls/pull/3) adds the
explicit provider factory and adapter interfaces. The compatibility merge
preserves complete-response validation and the physical-page contract. Validation is the synthetic suite
above. Revert this follow-up commit, or the integration merge with its first
parent after review, to restore the prior behavior without deleting history;
that restoration also reintroduces the silent-discard defect. A complete backup
and restored-clone integrity check are recorded in the private quality-run dossier.
