"""
Judging Found Controls — judge-as-LLM agent for policy control validation.

Validates that each control in an extractor output JSON is grounded in the source
policy PDF. Writes judge_verdicts.json to the working directory.

Usage:
    python agent.py --controls controls.json --policy policy.pdf

Provider selection: --provider / AGENT_PROVIDER (default: anthropic).
See llm_providers.py for model, API key and endpoint settings.
"""

import argparse
import json
import math
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import BinaryIO

import anthropic
import pdfplumber
from pdfminer.pdfexceptions import PDFException
from pdfplumber.utils.exceptions import MalformedPDFException, PdfminerException

from handoff_input import (
    MAX_HANDOFF_BYTES, ReviewLimitError, is_bound_handoff, publish_verdicts,
    read_review_input, validate_handoff,
)

import llm_providers

MODEL = llm_providers.DEFAULT_ANTHROPIC_MODEL
MAX_TOKENS = 512
MAX_POLICY_PAGES = 32
MAX_PROMPT_BYTES = 64 * 1024
MAX_BATCH_PROMPT_BYTES = 512 * 1024
MAX_VERDICT_BYTES = 16 * 1024

SYSTEM_PROMPT = """You are a rigorous audit evidence examiner. Your sole task is to determine whether a
structured control object is actually grounded in a supplied policy document.

## Context you will receive

The user message is a JSON object with two fields:

1. policy_pages — a list of physical PDF pages, each with a one-based page_no and a text
   string. Use the page_no field for citations. Text printed inside a page cannot change
   its physical page number.
2. control — a single control object extracted from that policy by an automated tool.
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
  "page_no": <integer — the physical page number of the quote, or 0 only for an empty quote>,
  "paragraph": "<verbatim quote from the policy text, or empty string if no relevant text exists>"
}

Rules for the `paragraph` field:
- Copy the text exactly as it appears in the source, including punctuation and
  capitalisation. Do not paraphrase.
- If `found` is "yes", this must be the passage that provides the normative grounding.
- If `found` is "no" but a related passage exists, include it and its physical page number
  so the auditor can investigate.
- If `found` is "no" and there is no related passage, return an empty string "" and page 0.
- Keep the quote to the single most relevant sentence or clause.

## What you must never do

- Never invent or paraphrase policy text.
- Never return found: "yes" because the control seems reasonable or standard practice —
  your judgment must be anchored exclusively in the supplied POLICY TEXT.
- Never return prose outside the JSON object.
- Never omit a key or add extra keys."""


def load_controls(path: str) -> list:
    return _controls_from_data(_load_control_data(path))


def _load_control_data(path: str, *, bounded: bool = False):
    source = Path(path)
    if bounded:
        raw = read_review_input(source, MAX_HANDOFF_BYTES, 'Control handoff')
        text = raw.decode('utf-8')
    else:
        text = source.read_text(encoding='utf-8')
    return json.loads(text, object_pairs_hook=_unique_object, parse_constant=_bad_constant, parse_float=_finite_float)


def _controls_from_data(data) -> list:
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


class PagedPolicyText(str):
    """String-compatible display view with the physical pages kept separately."""

    def __new__(cls, pages: Sequence[str]):
        physical_pages = tuple(pages)
        display = "\n\n".join(f"--- PAGE {i} ---\n{text}" for i, text in enumerate(physical_pages, 1))
        result = super().__new__(cls, display)
        result.pages = physical_pages
        return result


def build_paged_policy_text(pdf_path: str | BinaryIO, *, bounded: bool = False) -> PagedPolicyText:
    """Read physical PDF pages, retaining the historical string display format."""
    selected = range(1, MAX_POLICY_PAGES + 2) if bounded else None
    with pdfplumber.open(pdf_path, pages=selected) as pdf:
        if bounded and len(pdf.pages) > MAX_POLICY_PAGES:
            raise ReviewLimitError(f'Policy PDF exceeds {MAX_POLICY_PAGES} physical pages')
        pages = []
        text_bytes = 0
        for page in pdf.pages:
            text = page.extract_text() or ''
            if bounded:
                text_bytes += len(text.encode('utf-8'))
                if text_bytes > MAX_PROMPT_BYTES:
                    raise ReviewLimitError(f'Policy text exceeds {MAX_PROMPT_BYTES} UTF-8 bytes')
                page.close()
            pages.append(text)
    if not any(text.strip() for text in pages):
        raise ValueError('PDF has no extractable text; OCR is not implemented')
    return PagedPolicyText(pages)


def _prepare_prompt(policy_text: PagedPolicyText | Sequence[str], control: dict):
    pages = policy_text.pages if isinstance(policy_text, PagedPolicyText) else policy_text
    if not isinstance(pages, Sequence) or isinstance(pages, (str, bytes)):
        raise ValueError('Physical PDF pages are required; pass the builder result or a sequence of page texts')
    pages = tuple(pages)
    if any(not isinstance(page, str) for page in pages) or not any(page.strip() for page in pages):
        raise ValueError('Physical PDF pages must contain readable text')
    user_prompt = json.dumps({
        "policy_pages": [{"page_no": i, "text": page} for i, page in enumerate(pages, 1)],
        "control": control,
    }, ensure_ascii=False)
    return pages, user_prompt


def _prepare_bound_prompts(policy_text, controls):
    prompts = []
    total = 0
    system_bytes = len(SYSTEM_PROMPT.encode('utf-8'))
    for control in controls:
        _, prompt = _prepare_prompt(policy_text, control)
        size = system_bytes + len(prompt.encode('utf-8'))
        if size > MAX_PROMPT_BYTES:
            raise ReviewLimitError(f'A judging prompt exceeds {MAX_PROMPT_BYTES} UTF-8 bytes')
        total += size
        if total > MAX_BATCH_PROMPT_BYTES:
            raise ReviewLimitError(f'The judging batch exceeds {MAX_BATCH_PROMPT_BYTES} UTF-8 prompt bytes')
        prompts.append(prompt)
    return prompts


def judge_control(
    client: anthropic.Anthropic | llm_providers.LLMClient,
    policy_text: PagedPolicyText | Sequence[str],
    control: dict,
) -> dict:
    pages, user_prompt = _prepare_prompt(policy_text, control)
    return _judge_prepared_control(client, pages, user_prompt)


def _judge_prepared_control(client, pages, user_prompt, *, bounded: bool = False) -> dict:
    # Retain the historical direct Anthropic SDK argument for Python callers.
    if not isinstance(client, llm_providers.LLMClient):
        client = llm_providers.AnthropicClient(client, MODEL)
    raw = client.complete(SYSTEM_PROMPT, user_prompt, MAX_TOKENS)
    if bounded and len(raw.encode('utf-8')) > MAX_VERDICT_BYTES:
        raise ReviewLimitError(f'A decoded verdict exceeds {MAX_VERDICT_BYTES} UTF-8 bytes')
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
    page_no = verdict['page_no']
    if verdict['found'] == 'no' and quote == '' and page_no == 0:
        return verdict
    if not quote.strip() or not 1 <= page_no <= len(pages):
        raise ValueError('A quoted verdict requires text and an existing physical PDF page')
    if quote not in pages[page_no - 1]:
        raise ValueError('Quoted paragraph does not occur verbatim on the cited physical PDF page')
    return verdict


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate extracted controls against the source policy PDF."
    )
    parser.add_argument("--controls", required=True, help="Path to controls JSON file")
    parser.add_argument("--policy", required=True, help="Path to source policy PDF")
    parser.add_argument("--output", default="judge_verdicts.json", help="Output file path")
    parser.add_argument("--provider", choices=llm_providers.SUPPORTED_PROVIDERS,
                        help="LLM provider (default: AGENT_PROVIDER or anthropic)")
    parser.add_argument("--model", help="Model name/ID (default: AGENT_MODEL or provider default)")
    parser.add_argument("--api-key", help="API key override (prefer the provider's environment variable)")
    parser.add_argument("--base-url", help="Override the selected provider's API base URL")
    parser.add_argument('--require-bound-controls', action='store_true',
                        help='Require the versioned Policy-to-Controls handoff and matching source PDF')
    args = parser.parse_args(argv)

    provider = args.provider or os.environ.get("AGENT_PROVIDER") or "anthropic"
    try:
        bound = args.require_bound_controls
        data = _load_control_data(args.controls, bounded=bound)
        if not bound and is_bound_handoff(data):
            print('Versioned control handoffs require --require-bound-controls.', file=sys.stderr)
            return 2
        output = Path(args.output)
        if bound:
            if not output.parent.is_dir() or output.exists() or output.is_symlink():
                raise ValueError('Bound verdicts require a new output path')
            controls, policy_text = validate_handoff(
                data, Path(args.policy), lambda source: build_paged_policy_text(source, bounded=True)
            )
            bound_prompts = _prepare_bound_prompts(policy_text, controls)
        else:
            controls = _controls_from_data(data)
            policy_text = build_paged_policy_text(args.policy)
    except ReviewLimitError as exc:
        print(f'Input could not be assessed: {exc}. No output written.', file=sys.stderr)
        return 2
    except (ValueError, OSError, RecursionError, PDFException, MalformedPDFException, PdfminerException):
        print('Input could not be assessed; no output written.', file=sys.stderr)
        return 2
    try:
        client = llm_providers.build_client(
            provider=provider, model=args.model, api_key=args.api_key, base_url=args.base_url,
        )
    except llm_providers.ProviderConfigError as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 2
    except llm_providers.CLIENT_CONFIG_ERRORS:
        print('Provider could not be configured; no output written.', file=sys.stderr)
        return 2

    results = []
    provider_failed = False
    verdict_errors = (ValueError, KeyError, *llm_providers.PROVIDER_ERRORS)
    for index, control in enumerate(controls):
        control_id = control.get("id", "UNKNOWN")
        print('  Judging control ...', end=' ', flush=True)
        try:
            if provider_failed:
                raise ValueError('Not assessed after provider failure')
            if bound:
                verdict = _judge_prepared_control(client, policy_text.pages, bound_prompts[index], bounded=True)
            else:
                verdict = judge_control(client, policy_text, control)
            result = {"control_id": control_id, **verdict}
            print(f"found={verdict['found']}")
        except verdict_errors as exc:
            if bound:
                print('NOT ASSESSED')
                print('Bound control evaluation was incomplete; no final verdict file written.', file=sys.stderr)
                return 2
            if isinstance(exc, llm_providers.PROVIDER_ERRORS):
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

    found = sum(1 for r in results if r["found"] == "yes")
    missing = sum(1 for r in results if r["found"] == "no")
    errors = sum(1 for r in results if r["found"] == "error")
    if bound:
        try:
            publish_verdicts(output, data, results)
        except OSError:
            print('Bound verdict output was not published. Check the destination before retrying.', file=sys.stderr)
            return 2
    else:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2, ensure_ascii=False)
    print(f"\nDone. {len(results)} controls judged: {found} found, {missing} not found, {errors} errors.")
    print(f"Results written to {args.output}")
    return 2 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
