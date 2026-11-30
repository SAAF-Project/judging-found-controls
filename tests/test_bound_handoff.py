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
from handoff_input import FORMAT, digest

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
        pdf = FPDF()
        for content in (label, QUOTE):
            pdf.add_page()
            pdf.set_font('Helvetica', size=12)
            pdf.cell(text=content)
        pdf.output(str(self.policy))

    def write_package(self):
        canonical = json.dumps(self.payload, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode()
        self.controls.write_text(json.dumps({**self.payload, 'payload_sha256': sha256(canonical).hexdigest()}))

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
