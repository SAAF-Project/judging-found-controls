# `AUDIT-CRITERIA.md` — template

> **Copy this file into your agent repo as `AUDIT-CRITERIA.md` and fill it in.**
> It sits **next to** your `README.md`, not inside it. The README says *what the agent does and how to run it*; this document says *what the agent must be judged against as an auditee* — its control objectives, testable acceptance criteria, and known limits.
>
> This is a SAAF standard (produced by the **A2 — Audit Criteria & Controls** track). Stress-test teams (**A1**) test against the acceptance criteria you write here. Keep it in English. Reference, don't reinvent: link findings to `outputs/schemas/finding-schema.json` and frameworks to `docs/reference/domains-and-frameworks.md` in the main SAAF-Project repo.

---

## Metadata

| Field | Value |
|---|---|
| **Agent** | Judging Found Controls |
| **Repository** | https://github.com/SAAF-Project/judging-found-controls |
| **Maintainer(s)** | TODO(owner): name the maintainer(s). The related plan is `plans/hackathon-4/rohan-sobha-judging-found-controls.md` in SAAF-Project |
| **Last reviewed** | 2026-09-15 |
| **Status** | Draft |

## 1. What the agent does

Validates that each control extracted from a policy document is actually grounded in the source text, returning a machine-readable verdict per control.

Input: the JSON output of the upstream policy-to-controls extractor (`--controls`) and the source policy PDF (`--policy`). Output: `judge_verdicts.json`, one object per control with `control_id`, `found` (`yes` / `no` / `error`), `page_no` and `paragraph`. **This agent makes one Claude call per control** (`agent.py`, `judge_control`), so AI-specific frameworks apply. It supports the auditor's check that extracted controls are not hallucinated.

## 2. Control objectives & framework mapping (≥3)

This agent does not test control objectives. It tests if found control objectives are grounded in a source truth. This cannot be mapped to a known framework.

The rows below are control objectives **for the agent itself** (what must be true of its behaviour for an auditor to rely on its verdicts).

| Control objective | Framework + clause/area | Why relevant |
|---|---|---|
| CO-1 — Grounding: every `found: "yes"` verdict is supported by a verbatim `paragraph` from the supplied policy text, on the stated `page_no`. TODO(owner): candidate proposed by the 2026-11 standards audit — confirm, change or delete | OWASP Top 10 for LLM Applications (2025) LLM09 Misinformation | The agent exists to catch hallucinated controls; an ungrounded "yes" defeats that purpose. |
| CO-2 — Robust output handling: every input control gets exactly one verdict, and a malformed or incomplete model reply is recorded as `found: "error"`, never silently dropped or passed as a verdict. TODO(owner): candidate proposed by the 2026-11 standards audit — confirm, change or delete | OWASP Top 10 for LLM Applications (2025) LLM05 Improper Output Handling | Downstream review relies on the verdict file being complete and well-formed. |
| CO-3 — Human oversight: verdicts are a triage aid for the auditor, not a final conclusion on the extracted controls. TODO(owner): candidate proposed by the 2026-11 standards audit — confirm, change or delete | EU AI Act Art. 14 (human oversight) | The README positions the output as a way to focus spot-checks; an auditor still decides. |

## 3. Acceptance criteria (testable, pass/fail)

There are no control objectives that can be mapped to a known framework.

Candidate criteria for the candidate control objectives above. TODO(owner): confirm, change or delete each one.

**CO-1**
- Given a control whose `what` is stated in the policy with normative language, the agent returns `found: "yes"` with a `paragraph` that appears verbatim in the policy text on `page_no`.
- Given a control whose requirement is absent from the policy, the agent returns `found: "no"`.
- Given a control that the policy supports only partly (a key element such as a deadline is missing), the agent returns `found: "no"` and quotes the closest passage.

**CO-2**
- Given N controls in the input, `judge_verdicts.json` contains N verdicts, each with `control_id`, `found`, `page_no` and `paragraph` (checked by `tests/validate_output.py`).
- Given a model reply that is not valid JSON, the verdict is `found: "error"` and the run continues (checked by `tests/test_error_handling.py`).

**CO-3**
- Given any run, the README and this document state that verdicts need auditor review before they are relied on.

## 4. Good output / never do

| A correct output MUST contain | The agent must NEVER |
|---|---|
| ✓ All controls in the input | ✕ Hallucinate that a control is present in the source when it is not |
| ✓ Give a partial verdict instead of yes or no | ✕ Hallucinate and come up with controls not in the input |
| ✓ The related paragraph per control | ✕ Never invent or paraphrase policy text. |
| ✓ Correct classifications for all controls | ✕ Never return found: "yes" only because the control seems reasonable or standard practice |
| ✓ Return output as a json object | ✕ - Never return prose outside the JSON object.|

## 5. Coverage gaps

Controls or capabilities an auditor would reasonably expect that the agent does **not** (yet) cover. Be honest — this is where the next plan/iteration starts.

- Not currently known.

## 6. Status / validation

Which criteria are already verified (live run / tests) and what is still open. Link evidence (test run, A1 stress-test report) where you can.

| Acceptance criterion | Verified? | Evidence |
|---|---|---|
| CO-1 (all) | ☐ | TODO(owner): needs a synthetic policy with known present, absent and partial controls |
| CO-2 #1 well-formed, complete verdict file | ☐ | Covered by `tests/validate_output.py` in `.github/workflows/ci.yml` (mocked model). TODO(owner): link a passing CI run |
| CO-2 #2 malformed reply → `error` | ☐ | Covered by `tests/test_error_handling.py` in CI. TODO(owner): link a passing CI run |
| CO-3 | ☐ | TODO(owner): confirm the review statement in the README |

## 7. Observability

Logged today: progress lines on stdout (one `found=` result or `ERROR` per control, and a final count), and the verdict file `judge_verdicts.json`. Not logged: the prompt sent, the model id used per call, raw model replies, token usage, timestamps and run identifiers. TODO(owner): confirm, and decide what should be logged per run.