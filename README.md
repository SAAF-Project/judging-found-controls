# Judging Found Controls

Validates that each control extracted from a policy document is actually grounded in the source text, returning a machine-readable verdict per control.

## How to run

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-your-key-here
python agent.py --controls samples/sample_controls.json --policy your_policy.pdf
```

The agent is model-agnostic and works with Anthropic, OpenAI (or any OpenAI-compatible
endpoint), or Ollama:

```bash
# Anthropic (default)
python agent.py --controls samples/sample_controls.json --policy your_policy.pdf \
  --provider anthropic --model claude-sonnet-4-6

# OpenAI (or an OpenAI-compatible endpoint via --base-url)
export OPENAI_API_KEY=sk-your-key-here
python agent.py --controls samples/sample_controls.json --policy your_policy.pdf \
  --provider openai --model gpt-4o-mini

# Ollama (local) — requires `ollama pull <model>` first
python agent.py --controls samples/sample_controls.json --policy your_policy.pdf \
  --provider ollama --model llama3.1
```

Provider, model, API key, and base URL can each be set via flag (`--provider`, `--model`,
`--api-key`, `--base-url`) or environment variable (`AGENT_PROVIDER`, `AGENT_MODEL`,
provider-specific `*_API_KEY`, provider-specific `*_BASE_URL`). See the docstring in
`llm_providers.py` for the full list.

## What it does

For each control extracted by the upstream policy-to-controls extractor, the agent re-reads the source policy text and returns a verdict (`found: yes/no`), the page number, and the verbatim paragraph that supports (or fails to support) the control. Auditors can then spot-check only the `found: no` items instead of re-reading the entire document.

Steps:
1. Loads the extractor output JSON (array of control objects) and the source policy PDF
2. Pages through the PDF using `pdfplumber`, inserting `--- PAGE <n> ---` markers
3. For each control, calls the configured LLM provider (`llm_providers.py`) with the full paged policy text and the control JSON
4. Parses the returned JSON verdict and assembles a result object
5. Writes all verdicts to `judge_verdicts.json`

## Input / output

- **Input:**
  - `--controls`: JSON file (array of control objects from the upstream extractor) — see `samples/sample_controls.json`
  - `--policy`: source policy PDF
- **Output:** `judge_verdicts.json` — array with `control_id`, `found` (`yes`/`no`/`error`), `page_no`, `paragraph`

See `samples/sample_verdicts.json` for an example output.

## Related plan

[Plan: Judging Found Controls](https://github.com/SAAF-Project/SAAF-Project/blob/main/plans/hackathon-4/rohan-sobha-judging-found-controls.md)

## Part of SAAF Project

[saaf-portal.vercel.app](https://saaf-portal.vercel.app)
