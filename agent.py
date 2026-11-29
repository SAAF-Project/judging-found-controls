"""
Judging Found Controls — judge-as-LLM agent for policy control validation.

Validates that each control in an extractor output JSON is grounded in the source
policy PDF. Writes judge_verdicts.json to the working directory.

Usage:
    python agent.py --controls controls.json --policy policy.pdf

Environment variables required:
    ANTHROPIC_API_KEY
"""

import argparse
import json
import math
import os
import sys
from pathlib import Path
from typing import Optional

import anthropic
import pdfplumber
from pdfminer.pdfexceptions import PDFException

MODEL = "claude-sonnet-4-6"
MAX_TOKENS = 512

SYSTEM_PROMPT = """You are a rigorous audit evidence examiner. Your sole task is to determine whether a
structured control object is actually grounded in a supplied policy document.

## Context you will receive

The user message will contain two parts, clearly delimited:

1. POLICY TEXT — the full text of the source policy document, with page boundaries marked
   as "--- PAGE <n> ---". Treat page numbers as authoritative.
2. CONTROL JSON — a single control object extracted from that policy by an automated tool.
   It has the following fields: id, who, what, why, when, where, how, source_anchor,
   open_questions.

## Your task

Read the POLICY TEXT carefully. Then decide whether the normative requirement described in
the CONTROL's `what` field is actually stated in, or clearly and unambiguously implied by,
a specific passage in the POLICY TEXT.

Apply the following decision rules:

FOUND = "yes" if and only if:
  - The policy contains explicit normative language (shall, must, is required to, will) that
    directly supports the control's `what` field, OR
  - The policy contains language that unambiguously implies the requirement with no
    reasonable alternative interpretation.

FOUND = "no" if:
  - The control's `what` describes a requirement not mentioned in the policy at all.
  - The policy mentions the topic but only in an informative, explanatory, or aspirational
    way (e.g. "it is recommended", "may", "should consider") — normative intent is absent.
  - The control combines two separate policy statements whose combination creates a new
    requirement not individually stated.
  - The source_anchor reference in the control JSON points to a section that does not
    contain the claimed language.

PARTIAL SUPPORT: There is no "partial" verdict. If the policy partially supports the
control but key normative elements are missing (e.g. the 24-hour deadline is absent from
the text), return `found: "no"` and use the `paragraph` field to quote the closest
matching passage so the auditor can see what is actually there.

## Output format — STRICT

Return ONLY a single valid JSON object. Do not include any prose, markdown, code fences,
or explanation outside the JSON object. The object must have exactly these three keys:

{
  "found": "yes" | "no",
  "page_no": <integer — the page number of the supporting paragraph, or 0 if not found>,
  "paragraph": "<verbatim quote from the policy text, or empty string if no relevant text exists>"
}

Rules for the `paragraph` field:
- Copy the text exactly as it appears in the source, including punctuation and
  capitalisation. Do not paraphrase.
- If `found` is "yes", this must be the passage that provides the normative grounding.
- If `found` is "no" but a related passage exists, include that passage here so the
  auditor can investigate.
- If `found` is "no" and there is no related passage at all, return an empty string "".
- Keep the quote to the single most relevant sentence or clause.

## What you must never do

- Never invent or paraphrase policy text.
- Never return found: "yes" because the control seems reasonable or standard practice —
  your judgment must be anchored exclusively in the supplied POLICY TEXT.
- Never return prose outside the JSON object.
- Never omit a key or add extra keys."""


def load_controls(path: str) -> list:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f, object_pairs_hook=_unique_object, parse_constant=_bad_constant, parse_float=_finite_float)
    if isinstance(data, dict) and "controls" in data:
        data = data['controls']
    if not isinstance(data, list) or not data:
        raise ValueError('Controls must be a non-empty array')
    ids = set()
    for control in data:
        if not isinstance(control, dict) or not isinstance(control.get('id'), str) or not control['id'].strip():
            raise ValueError('Each control needs a non-empty string id')
        if control['id'] in ids:
            raise ValueError('Control ids must be unique')
        ids.add(control['id'])
    return data


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON property')
        result[key] = value
    return result


def _bad_constant(value):
    raise ValueError('Non-finite JSON value')


def _finite_float(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError('Non-finite JSON value')
    return result


def build_paged_policy_text(pdf_path: str) -> str:
    pages = []
    readable = False
    with pdfplumber.open(pdf_path) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            text: Optional[str] = page.extract_text()
            readable = readable or bool(text and text.strip())
            pages.append(f"--- PAGE {i} ---\n{text or ''}")
    if not readable:
        raise ValueError('PDF has no extractable text; OCR is not implemented')
    return "\n\n".join(pages)


def judge_control(
    client: anthropic.Anthropic,
    policy_text: str,
    control: dict,
) -> dict:
    user_prompt = (
        f"POLICY TEXT:\n{policy_text}\n\n"
        f"CONTROL JSON:\n{json.dumps(control, indent=2, ensure_ascii=False)}"
    )
    message = client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_prompt}],
    )
    if getattr(message, 'stop_reason', None) != 'end_turn':
        raise ValueError('Model response incomplete or completion unknown')
    content = getattr(message, 'content', None)
    if not isinstance(content, list) or not content:
        raise ValueError('Model returned no text verdict')
    if any(getattr(block, 'type', None) != 'text' or
           not isinstance(getattr(block, 'text', None), str) for block in content):
        raise ValueError('Model verdict must contain only text blocks')
    # Validate the complete reply, never accept a first block while discarding
    # another verdict, explanation or tool request that follows it.
    raw = "\n".join(block.text for block in content).strip()
    try:
        verdict = json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_bad_constant, parse_float=_finite_float)
    except ValueError:
        raise ValueError('Model returned invalid or ambiguous JSON') from None
    if not isinstance(verdict, dict) or set(verdict) != {'found', 'page_no', 'paragraph'}:
        raise ValueError('Verdict must contain exactly found, page_no and paragraph')
    if verdict['found'] not in ('yes', 'no'):
        raise ValueError('Invalid found value')
    if type(verdict['page_no']) is not int or verdict['page_no'] < 0:
        raise ValueError('Page number must be a non-negative integer')
    quote = verdict['paragraph']
    if not isinstance(quote, str):
        raise ValueError('Paragraph must be text')
    if verdict['found'] == 'yes' and (not quote.strip() or verdict['page_no'] == 0):
        raise ValueError('A positive verdict requires a quote and positive page number')
    if quote and quote not in policy_text:
        raise ValueError('Quoted paragraph does not occur verbatim in the extracted policy')
    return verdict


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate extracted controls against the source policy PDF."
    )
    parser.add_argument("--controls", required=True, help="Path to controls JSON file")
    parser.add_argument("--policy", required=True, help="Path to source policy PDF")
    parser.add_argument("--output", default="judge_verdicts.json", help="Output file path")
    args = parser.parse_args(argv)

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        print('Error: ANTHROPIC_API_KEY is not set.', file=sys.stderr)
        return 2

    try:
        controls = load_controls(args.controls)
        policy_text = build_paged_policy_text(args.policy)
    except (ValueError, OSError, PDFException):
        print('Input could not be assessed; no output written.', file=sys.stderr)
        return 2
    client = anthropic.Anthropic(api_key=api_key, max_retries=0, timeout=60.0)

    results = []
    provider_failed = False
    for control in controls:
        control_id = control.get("id", "UNKNOWN")
        print('  Judging control ...', end=' ', flush=True)
        try:
            if provider_failed:
                raise ValueError('Not assessed after provider failure')
            verdict = judge_control(client, policy_text, control)
            result = {"control_id": control_id, **verdict}
            print(f"found={verdict['found']}")
        except (ValueError, KeyError, anthropic.AnthropicError) as exc:
            if isinstance(exc, anthropic.AnthropicError):
                provider_failed = True
            # Keep provider errors/raw policy text out of output and CI logs.
            reason = 'Provider failure; outcome not assessed' if provider_failed else 'Invalid model verdict; outcome not assessed'
            print('NOT ASSESSED')
            result = {
                "control_id": control_id,
                "found": "error",
                "page_no": 0,
                "paragraph": reason,
            }
        results.append(result)

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)

    found = sum(1 for r in results if r["found"] == "yes")
    missing = sum(1 for r in results if r["found"] == "no")
    errors = sum(1 for r in results if r["found"] == "error")
    print(f"\nDone. {len(results)} controls judged: {found} found, {missing} not found, {errors} errors.")
    print(f"Results written to {args.output}")
    return 2 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
