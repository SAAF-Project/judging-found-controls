# Judging Found Controls — audit criteria

Technical review: 2026-11-23. Draft component criteria; owner acceptance remains
open. This replaces the unfilled template and contradictory partial-verdict claim,
not SAAF's nine standards. Record exact commit, dependency constraints, Python
version, command, execution date and outcome. Missing evaluations remain **not
assessed**. There is no claimed legal or normative crosswalk.

| ID | Type | Criterion | Evidence |
|---|---|---|---|
| CO-1 | [code] | Non-empty control arrays contain unique string IDs; malformed input is rejected before constructing a provider client or replacing output. | `InputAndCli.test_controls_require_a_nonempty_array_of_unique_identified_objects`, `test_invalid_input_does_not_construct_provider_or_replace_output` |
| CO-2 | [code] | All blocks of a completed model reply are text and together contain exactly found/page_no/paragraph with valid enum/types. Every quotation is verbatim on its cited physical page. A result with no quotation is valid only for found=no and page_no=0. Extra control identity, malformed JSON, duplicate/non-finite values and unknown completion states fail. | `VerdictContract` and native `InputAndCli` PDF test |
| CO-3 | [code] | In ordinary unbound mode, model errors stay explicit error records with original IDs and exit 2. Provider failure prevents subsequent requests. Provider exception text is omitted. | `test_provider_failure_marks_remaining_controls_without_more_requests`, `test_malformed_response_stays_error_with_matching_input_ids` |
| JFC-004 | [code] | The real PDF parser and all three existing smoke-test intentions work on synthetic data in a fresh installation, independent of cached virtualenvs. | `create_sample_pdf.py`, `run_agent_mocked.py`, `validate_output.py`, `test_error_handling.py`; CI Python 3.11/3.12 |
| JFC-005 | [code] | PDF without extractable text is not treated as evidence. | `test_textless_pdf_is_not_assessed` |
| CO-4 | [code] | The selected backend supplies one complete text verdict to the same parser. Wrong physical pages and incomplete OpenAI-compatible replies fail. Provider errors prevent further requests without retries or fallback. Ordinary-mode error records retain the original IDs. | `tests/test_providers.py` uses the Anthropic and OpenAI SDKs with synthetic capture transports, including Ollama routing. |
| JFC-006 | [llm] | A quoted passage genuinely supports the normative control despite adversarial source instructions. | Not assessed: separate approved evaluation set, model version/budget and human labels needed |

All automated tests use fake model responses. PDF extraction uses generated
synthetic PDFs, including the three-page test with a printed page marker. The
suite includes contract and provider transport matrices plus the CLI, PDF,
output and error smoke scripts. Live model evaluation remains separate.

`found: yes` is a draft judgement. Exact matching against the extracted text of
the cited physical page establishes quotation placement. Review covers normative
meaning, document authenticity and the PDF's rendered page labels.
There is no partial status in the current contract: yes/no are model proposals;
error means no accepted assessment. Human review must cover positive results too.

No reviewer authentication, immutable run evidence, monetary run budget,
production retention or provider-region enforcement is
implemented. Provider-extension PR #3 enables explicit selection and retains
Anthropic as the default. Rights and named ownership remain unresolved. A previous output file kept after input failure is historical, never
fresh successful evidence; consumers must check the exit status.


Follow-up evidence (29 November 2026): complete-response tests reject extra text,
multiple verdicts and mixed tool blocks; split text containing one JSON verdict
is accepted. CLI regression keeps both original control IDs on rejected replies.
The producer relationship remains optional and `depends_on` is empty.

### Versioned Policy-to-Controls intake

The proposed `mandate.data_handoffs` entry in [agent.yaml](agent.yaml) describes
the optional `saaf.policy-controls.judging.v1` producer contract. Run
`--require-bound-controls` with the original policy PDF. The generic control
input remains available. This manifest annotation was prepared with AI
assistance for the SAAF symposium on 8 December 2026.

[code] JFC-007 Recognizable envelopes require explicit bound intake. A bound run
verifies the input profile, PDF bytes, physical-page texts, unique IDs, count
and citations before creating the selected provider client. The result carries
the policy, page-text and control-payload digests. Incomplete bound runs stop
subsequent model requests and create no final verdict file. Verify these
conditions with `tests/test_bound_handoff.py`.
The manual audit judgment and authenticity of the policy remain separate.

[code] JFC-008 The bound route refuses non-regular files and input beyond its
documented byte, page, control-count or aggregate prompt budgets before creating
a provider client. An oversized decoded verdict stops the run without a final
file or further requests. Boundary checks use native synthetic PDFs and mocked
provider responses in `tests/test_bound_handoff.py`. This criterion covers the
application limits in the README. Billing and whole-run deadlines remain open.

[code] JFC-009 Explicit Linux isolated parsing receives only the bytes the
bound parent verified and runs the same native PDF extraction under documented
process limits while preserving stricter inherited limits. The parent
validates the version, PDF digest and ordered page response and keeps the
producer's page-text and citation checks. Worker
failures, unavailable isolation and invalid responses terminate before provider
setup and publication. `tests/test_isolated_pdf.py` checks the pinned fictional
producer-to-judge handoff with offline verdicts and exercises Linux memory and
file-size boundaries and stricter inherited limits. The Ubuntu test matrix
covers Python 3.11 and 3.12. This evidence covers resource separation for
parsing. Host access controls, live provider evaluation and owner acceptance
remain open.

This draft criterion was prepared with AI assistance for the SAAF symposium
on 8 December 2026.
