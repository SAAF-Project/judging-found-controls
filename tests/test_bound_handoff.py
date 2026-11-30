"""Run bound and ordinary Judging inputs without external model calls."""
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest import mock

from fpdf import FPDF

import agent
from handoff_input import FORMAT, MAX_CONTROLS, MAX_HANDOFF_BYTES, MAX_POLICY_BYTES, digest

QUOTE = 'Retain the approval record.'


class BoundHandoff(unittest.TestCase):
    def setUp(self):
        self.scratch = TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        root = Path(self.scratch.name)
        self.policy = root / 'policy.pdf'
        self.controls = root / 'controls.json'
        self.output = root / 'results.json'
        self.write_policy('Draft policy heading.')
        self.row = {'id': 'POL-IAM-001', 'who': 'TBD', 'what': QUOTE, 'why': 'Review evidence',
                    'when': 'TBD', 'where': 'TBD', 'how': 'TBD', 'open_questions': [],
                    'source_anchor': f'Physical PDF page 2: {QUOTE}',
                    'source_anchors': [{'page_no': 2, 'quote': QUOTE}]}
        self.payload = {'format': FORMAT, 'status': 'draft_controls', 'controls_count': 1,
                        'controls': [self.row], 'policy': {'name': self.policy.name, 'physical_pages': 2,
                        'sha256': sha256(self.policy.read_bytes()).hexdigest(),
                        'page_text_sha256': digest(agent.build_paged_policy_text(str(self.policy)).pages)}}
        self.args = ['--controls', str(self.controls), '--policy', str(self.policy), '--output', str(self.output),
                     '--require-bound-controls']
        self.enterContext(mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'synthetic-only'}, clear=True))

    def write_policy(self, label):
        self.write_pages((label, QUOTE))

    def write_pages(self, contents):
        pdf = FPDF()
        for content in contents:
            pdf.add_page()
            pdf.set_font('Helvetica', size=12)
            pdf.cell(text=content)
        pdf.output(str(self.policy))

    def write_package(self):
        canonical = json.dumps(self.payload, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode()
        self.controls.write_text(json.dumps({**self.payload, 'payload_sha256': sha256(canonical).hexdigest()}))

    def provider_stub(self):
        client = mock.Mock()
        client.messages.create.return_value = SimpleNamespace(stop_reason='end_turn', content=[
            SimpleNamespace(type='text', text='{"found":"no","page_no":0,"paragraph":""}')])
        return client

    def assert_stops_before_provider(self):
        with mock.patch.object(agent.llm_providers, 'build_client') as factory:
            self.assertEqual(agent.main(self.args), 2)
        factory.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_handoff_file_accepts_exact_byte_limit_and_refuses_extra_byte(self):
        self.write_package()
        package = self.controls.read_bytes().ljust(MAX_HANDOFF_BYTES)
        self.controls.write_bytes(package + b' ')
        self.assert_stops_before_provider()
        self.controls.write_bytes(package)
        client = self.provider_stub()
        with mock.patch.object(agent.anthropic, 'Anthropic', return_value=client):
            self.assertEqual(agent.main(self.args), 0)
        client.messages.create.assert_called_once()

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'requires a POSIX special file')
    def test_nonregular_handoff_is_refused_without_blocking(self):
        os.mkfifo(self.controls)
        self.assert_stops_before_provider()

    def test_pdf_over_byte_limit_is_not_parsed(self):
        self.write_package()
        with self.policy.open('r+b') as stream:
            stream.truncate(MAX_POLICY_BYTES + 1)
        with mock.patch.object(agent.pdfplumber, 'open') as parser:
            self.assert_stops_before_provider()
        parser.assert_not_called()

    def test_control_count_limit_is_applied_before_reading_pdf(self):
        controls = [self.row | {'id': f'C-{index}'} for index in range(MAX_CONTROLS + 1)]
        self.payload.update(controls=controls, controls_count=len(controls))
        self.write_package()
        with mock.patch.object(agent.pdfplumber, 'open') as parser:
            self.assert_stops_before_provider()
        parser.assert_not_called()
        self.payload.update(controls=controls[:-1], controls_count=MAX_CONTROLS)
        self.write_package()
        client = self.provider_stub()
        with mock.patch.object(agent.anthropic, 'Anthropic', return_value=client):
            self.assertEqual(agent.main(self.args), 0)
        self.assertEqual(client.messages.create.call_count, MAX_CONTROLS)
        self.assertTrue(all(call.kwargs['max_tokens'] == 512 for call in client.messages.create.call_args_list))

    def test_page_limit_accepts_exact_count_and_refuses_additional_physical_page(self):
        pages = ('Heading', QUOTE) + ('Other text',) * (agent.MAX_POLICY_PAGES - 2)
        for extra in (True, False):
            with self.subTest(extra=extra):
                self.write_pages(pages + ('Last physical page',) if extra else pages)
                parsed = agent.build_paged_policy_text(str(self.policy))
                self.payload['policy'].update(sha256=sha256(self.policy.read_bytes()).hexdigest(),
                                              physical_pages=len(parsed.pages), page_text_sha256=digest(parsed.pages))
                self.write_package()
                if extra:
                    self.assert_stops_before_provider()
                else:
                    client = self.provider_stub()
                    with mock.patch.object(agent.anthropic, 'Anthropic', return_value=client):
                        self.assertEqual(agent.main(self.args), 0)
                    client.messages.create.assert_called_once()

    def test_extracted_text_is_limited_in_utf8_before_provider(self):
        self.write_package()
        page = mock.Mock()
        page.extract_text.return_value = 'é' * (agent.MAX_PROMPT_BYTES // 2 + 1)
        pdf = mock.MagicMock()
        pdf.__enter__.return_value.pages = [page]
        with mock.patch.object(agent.pdfplumber, 'open', return_value=pdf):
            self.assert_stops_before_provider()

    def test_late_oversized_prompt_stops_whole_batch_before_first_call(self):
        controls = [self.row, self.row | {'id': 'C-2', 'what': 'é' * (agent.MAX_PROMPT_BYTES // 2)}]
        self.payload.update(controls=controls, controls_count=len(controls))
        self.write_package()
        self.assert_stops_before_provider()

    def test_aggregate_budget_checks_exact_prepared_prompts_before_any_call(self):
        controls = [self.row, self.row | {'id': 'C-2', 'open_questions': ['Échéance?']}]
        self.payload.update(controls=controls, controls_count=len(controls))
        self.write_package()
        pages = agent.build_paged_policy_text(str(self.policy))
        prompt_sizes = [
            len(agent.SYSTEM_PROMPT.encode()) + len(agent._prepare_prompt(pages, control)[1].encode())
            for control in controls
        ]
        with mock.patch.object(agent, 'MAX_BATCH_PROMPT_BYTES', sum(prompt_sizes) - 1):
            self.assert_stops_before_provider()
        client = self.provider_stub()
        with mock.patch.object(agent, 'MAX_BATCH_PROMPT_BYTES', sum(prompt_sizes)), \
                mock.patch.object(agent.anthropic, 'Anthropic', return_value=client):
            self.assertEqual(agent.main(self.args), 0)
        self.assertEqual(client.messages.create.call_count, 2)

    def test_valid_json_with_excess_padding_stops_next_call_and_keeps_output_absent(self):
        self.payload.update(controls=[self.row, self.row | {'id': 'C-2'}], controls_count=2)
        self.write_package()
        client = self.provider_stub()
        block = client.messages.create.return_value.content[0]
        at_limit = block.text.ljust(agent.MAX_VERDICT_BYTES)
        block.text = at_limit + ' '
        with mock.patch.object(agent.anthropic, 'Anthropic', return_value=client):
            self.assertEqual(agent.main(self.args), 2)
        client.messages.create.assert_called_once()
        self.assertFalse(self.output.exists())
        block.text = at_limit
        client.reset_mock()
        with mock.patch.object(agent.anthropic, 'Anthropic', return_value=client):
            self.assertEqual(agent.main(self.args), 0)
        self.assertEqual(client.messages.create.call_count, 2)

    def test_openai_compatible_adapter_counts_padding_before_trimming(self):
        response = '{"found":"no","page_no":0,"paragraph":""}'
        message = SimpleNamespace(role='assistant', content=response + ' ')
        raw_client = mock.Mock()
        raw_client.chat.completions.create.return_value = SimpleNamespace(choices=[
            SimpleNamespace(index=0, finish_reason='stop', message=message)])
        adapter = agent.llm_providers.OpenAICompatibleClient(raw_client, 'fixture-model')
        with self.assertRaisesRegex(ValueError, 'byte limit'):
            adapter.complete('system', 'user', 512, max_text_bytes=len(response))
        self.assertEqual(adapter.complete('system', 'user', 512, max_text_bytes=len(response) + 1), response)

    def test_deeply_nested_decoded_verdict_uses_incomplete_exit_contract(self):
        self.payload.update(controls=[self.row, self.row | {'id': 'C-2'}], controls_count=2)
        self.write_package()
        client = self.provider_stub()
        client.messages.create.return_value.content[0].text = '[' * 1500 + '0' + ']' * 1500
        with mock.patch.object(agent.anthropic, 'Anthropic', return_value=client):
            self.assertEqual(agent.main(self.args), 2)
        client.messages.create.assert_called_once()
        self.assertFalse(self.output.exists())

    def test_bound_output_carries_exact_source_and_controls_digest(self):
        self.write_package()
        reply = {'found': 'yes', 'page_no': 2, 'paragraph': QUOTE}
        client = mock.Mock()
        client.messages.create.return_value = SimpleNamespace(stop_reason='end_turn', content=[
            SimpleNamespace(type='text', text=json.dumps(reply))])
        with mock.patch.object(agent.anthropic, 'Anthropic', return_value=client):
            self.assertEqual(agent.main(self.args), 0)
        package = json.loads(self.controls.read_text())
        result = json.loads(self.output.read_text())
        self.assertEqual(result['policy_sha256'], self.payload['policy']['sha256'])
        self.assertEqual(result['policy_page_text_sha256'], self.payload['policy']['page_text_sha256'])
        self.assertEqual(result['controls_payload_sha256'], package['payload_sha256'])
        self.assertEqual(result['verdicts'], [{'control_id': self.row['id'], **reply}])

    def test_missing_or_incompatible_controls_stop_before_model(self):
        invalid = [self.payload | {'controls': []}, self.payload | {'controls_count': 2},
                   self.payload | {'controls_count': 2, 'controls': [self.row, self.row]},
                   self.payload | {'format': 'saaf.policy-controls.judging.v2'},
                   self.payload | {'controls': [self.row | {'source_anchors': [{'page_no': 1, 'quote': QUOTE}]}]}]
        for payload in invalid:
            with self.subTest(payload=payload), mock.patch.object(agent.llm_providers, 'build_client') as factory:
                self.payload = payload
                self.write_package()
                self.assertEqual(agent.main(self.args), 2)
                factory.assert_not_called()
                self.assertFalse(self.output.exists())

    def test_same_quote_on_same_page_in_replacement_policy_is_refused(self):
        self.write_package()
        self.write_policy('Changed policy heading.')
        with mock.patch.object(agent.llm_providers, 'build_client') as factory:
            self.assertEqual(agent.main(self.args), 2)
        factory.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_required_bound_mode_does_not_accept_legacy_json(self):
        self.controls.write_text(json.dumps([self.row]))
        with mock.patch.object(agent.llm_providers, 'build_client') as factory:
            self.assertEqual(agent.main(self.args), 2)
        factory.assert_not_called()

    def test_complete_envelope_requires_explicit_mode(self):
        self.write_package()
        with mock.patch.object(agent.llm_providers, 'build_client') as factory:
            self.assertEqual(agent.main(self.args[:-1]), 2)
        factory.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_stripped_envelope_cannot_fall_back_to_legacy(self):
        self.controls.write_text(json.dumps({'status': 'draft_controls', 'controls': [self.row]}))
        with mock.patch.object(agent.llm_providers, 'build_client') as factory:
            self.assertEqual(agent.main(self.args[:-1]), 2)
            factory.assert_not_called()
            self.controls.write_text(json.dumps({'controls': [self.row]}))
            self.assertEqual(agent.main(self.args), 2)
            factory.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_difference_on_unquoted_page_stops_before_model(self):
        self.write_package()
        divergent_pages = agent.PagedPolicyText(('Different extraction on first page.', QUOTE))
        with mock.patch.object(agent, 'build_paged_policy_text', return_value=divergent_pages), \
                mock.patch.object(agent.llm_providers, 'build_client') as factory:
            self.assertEqual(agent.main(self.args), 2)
        factory.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_incomplete_response_causes_no_final_bound_verdicts(self):
        self.write_package()
        client = mock.Mock()
        client.messages.create.return_value = SimpleNamespace(stop_reason='max_tokens', content=[])
        with mock.patch.object(agent.anthropic, 'Anthropic', return_value=client):
            self.assertEqual(agent.main(self.args), 2)
        client.messages.create.assert_called_once()
        self.assertFalse(self.output.exists())

    def test_output_conflict_preserves_previous_verdict_before_model(self):
        self.write_package()
        self.output.write_bytes(b'previous output')
        with mock.patch.object(agent.llm_providers, 'build_client') as factory:
            self.assertEqual(agent.main(self.args), 2)
        factory.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b'previous output')
