# Judging Found Controls

Validates that each control extracted from a policy document is actually grounded in the source text, returning a machine-readable verdict per control.

## How to run

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-your-key-here
python agent.py --controls samples/sample_controls.json --policy your_policy.pdf
```

## What it does

For each control extracted by the upstream policy-to-controls extractor, the agent re-reads the source policy text and returns a verdict (`found: yes/no`), the page number, and the verbatim paragraph that supports (or fails to support) the control. Auditors can then spot-check only the `found: no` items instead of re-reading the entire document.

Steps:
1. Loads the extractor output JSON (array of control objects) and the source policy PDF
2. Pages through the PDF using `pdfplumber`, inserting `--- PAGE <n> ---` markers
3. For each control, calls Claude with the full paged policy text and the control JSON
4. Parses the returned JSON verdict and assembles a result object
5. Writes all verdicts to `judge_verdicts.json`

## Input / output

- **Input:**
  - `--controls`: JSON file (array of control objects from the upstream extractor) — see `samples/sample_controls.json`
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
