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

### Versioned Policy-to-Controls handoff

Run the local producer-to-judge route with explicit bound intake:

```bash
python agent.py --require-bound-controls --controls controls.json --policy policy.pdf --output new-verdicts.json
```

Recognizable handoff envelopes require `--require-bound-controls`. Judging
verifies the PDF bytes, the exact ordered physical page texts, the control count,
the unique control IDs and each citation before constructing the selected
provider client. The first failed or unfinished verdict ends the run without
publishing a bound file. Complete results include the PDF, page-text and
control-payload hashes and the verdicts in control order. Keep the input handoff
and result together. Use a new output path.

The ordinary unbound CLI retains its array format and error behaviour. The
versioned transfer is a local draft check. Reviewers still assess normative
coverage, accuracy and authorisation to use the material.

The bound route accepts a regular JSON file up to 512 KiB, a regular PDF up to
8 MiB and 32 physical pages, and up to 20 controls. It prepares every request
before constructing a provider client. Extracted text and each combined system
and user prompt are capped at 64 KiB of UTF-8. The total prompt budget is
512 KiB per run, including the policy text repeated for each control. An input
above a limit ends the run with exit 2 before any provider call.

There is at most one request per control. Each request asks for at most 512
output tokens. A decoded verdict above 16 KiB is rejected before JSON parsing;
the SDK has already received the response at that point. The byte limits
describe application data. Exact token billing, transport response size, PDF
decompression cost and whole-run time need separate controls. These limits
were prepared with AI assistance for the SAAF symposium on 8 December 2026.

### Isolated PDF parsing on Linux

Add `--isolate-pdf` to an explicit bound run when native PDF extraction should
have its own process limits:

```bash
python agent.py --require-bound-controls --isolate-pdf --controls controls.json --policy policy.pdf --output new-verdicts.json
```

The parent checks the PDF digest and sends those same bytes through standard
input to the local Python worker. The worker receives a clean environment and
returns typed physical page texts with the PDF digest. The parent still checks
the producer's page count, page-text digest and citations before provider setup.

On Linux, the worker applies a 512 MiB address-space limit, a 3-second soft
and 4-second hard CPU-time limit, a 512 KiB file-size limit on its private
regular output file, and a zero core-file limit. It preserves any stricter
limits inherited from the parent. The parent waits at most 10 seconds for the
worker and reads at most 512 KiB plus one byte. Unsupported
systems, unavailable limits, incomplete parsing, timeouts and invalid worker
results end the run with exit 2 before provider setup or publication. The
existing bound and ordinary routes remain available when the flag is omitted.

These are process resource limits. Filesystem and network permissions remain
those of the operating-system account. Provider endpoints, billing and the
whole-run deadline require their own controls. This optional draft mode and
its synthetic checks were prepared with AI assistance for the SAAF symposium
on 8 December 2026.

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

- License: SAAF uses the [MIT licence](LICENSE) for its original work. See [coverage and exceptions](NOTICE.md) for the contributions covered here. Other authors retain their rights.
- Maintainer / contact: TODO(owner): name the maintainer and a contact channel.

## Related plan

[Plan: Judging Found Controls](https://github.com/SAAF-Project/SAAF-Project/blob/main/plans/hackathon-4/rohan-sobha-judging-found-controls.md)

## Part of SAAF Project

[saaf-portal.vercel.app](https://saaf-portal.vercel.app)

## Current evidence and limits

The manifest is descriptive and explicitly `confirmed: false`; maintenance ownership
and rights outside the MIT grant remain open. [AUDIT-CRITERIA.md](AUDIT-CRITERIA.md) replaces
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
python -m unittest discover -s tests -p test_bound_handoff.py -v
python -m unittest discover -s tests -p test_isolated_pdf.py -v
python tests/create_sample_pdf.py
python tests/run_agent_mocked.py
python tests/validate_output.py
python tests/test_error_handling.py
```

This runs the verdict, provider SDK transport, bound-intake and isolated-worker
tests, then the existing actual-PDF and mocked-model CLI smoke checks. The native
worker and kernel boundary checks run on Linux. Generated files stay ignored;
the pinned cross-component fixture is synthetic. Runtime `main()`/CLI returns 0
for completed structurally valid proposals and 2 for an incomplete assessment. Invalid input leaves old output untouched; check
the exit code and do not mistake old files for new evidence. Provider failure
marks remaining controls unassessed without further requests. SDK retries are
disabled, redirects are rejected and timeout is 60 seconds. Provider selection
remains fixed for the run.

The model's completion must be explicit. The response cannot replace a caller
control ID. Errors do not echo raw provider or model text. Anthropic needs an
`end_turn` with text blocks that together form one verdict. OpenAI and Ollama
need exactly one completed assistant choice with `finish_reason: stop`, text
content and no refusal, tool call, function call or audio output.

Output is local JSON. Authentication, retention/deletion, a monetary budget,
and live quality/injection testing remain open. The ordinary CLI retains its
existing input behaviour. The SDK tests use synthetic responses over
in-process transports.


## Handoff and complete-response follow-up

The ordinary Policy-to-Controls route emits segments. The local GAP-006 producer
candidate adds an optional `--judging-output` flag that exports the versioned
control handoff. The producer maps its `control_id` values to this consumer's
`id` values. Its exact revision and synthetic end-to-end evidence are recorded
with the local integration. `depends_on` remains empty because callers choose
the bound route explicitly.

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
preserves complete-response validation and the physical-page contract. The
synthetic suite above exercises both checks. Reverting the provider compatibility merge with its first parent
restores the Anthropic-only tree with its existing completion and citation
checks. This keeps the original contribution in the repository history.

## Interim SAAF review routing

The existing SAAF repository administrator handles code-owner review requests
through [CODEOWNERS](.github/CODEOWNERS) while the long-term maintainer
assignment is decided. The ownership entry records the current review route.
