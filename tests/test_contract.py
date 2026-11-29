"""Synthetic judge contract and no-network CLI error paths."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent

POLICY = '--- PAGE 1 ---\nAccess must be reviewed.'
VALID = {'found': 'yes', 'page_no': 1, 'paragraph': 'Access must be reviewed.'}


def client_for(payload, stop='end_turn'):
    message = SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(payload))], stop_reason=stop)
    client = mock.Mock()
    client.messages.create.return_value = message
    return client


class VerdictContract(unittest.TestCase):
    def test_positive_and_negative_controls(self):
        for record in (VALID, {'found': 'no', 'page_no': 0, 'paragraph': ''}):
            self.assertEqual(agent.judge_control(client_for(record), POLICY, {'id': 'C1'}), record)

    def test_shape_type_and_source_errors_are_not_valid_verdicts(self):
        invalid = [[], None, {}, VALID | {'control_id': 'forged'}, VALID | {'found': 'maybe'},
                   VALID | {'page_no': True}, VALID | {'page_no': -1}, VALID | {'page_no': 0},
                   VALID | {'paragraph': ''}, VALID | {'paragraph': 'invented quotation'},
                   VALID | {'paragraph': None}]
        for record in invalid:
            with self.subTest(record=record), self.assertRaises(ValueError):
                agent.judge_control(client_for(record), POLICY, {'id': 'C1'})

    def test_missing_or_incomplete_completion_is_rejected(self):
        for stop in (None, 'max_tokens', 'refusal', 'tool_use'):
            with self.subTest(stop=stop), self.assertRaises(ValueError):
                agent.judge_control(client_for(VALID, stop), POLICY, {'id': 'C1'})

    def test_duplicate_and_nonfinite_json_are_rejected(self):
        for raw in ['{"found":"yes","found":"no"}', '{"page_no":NaN}', '{"extra":1e999}']:
            client = client_for(VALID)
            client.messages.create.return_value.content[0].text = raw
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                agent.judge_control(client, POLICY, {'id': 'C1'})


    def test_all_text_blocks_must_form_one_complete_verdict(self):
        client = client_for(VALID)
        client.messages.create.return_value.content = [
            SimpleNamespace(type="text", text='{"found":"yes",'),
            SimpleNamespace(type="text", text='"page_no":1,"paragraph":"Access must be reviewed."}')]
        self.assertEqual(agent.judge_control(client, POLICY, {'id': 'C1'}), VALID)

    def test_extra_or_nontext_content_cannot_hide_behind_valid_first_block(self):
        for extra in (SimpleNamespace(type="text", text="Correction: the first verdict is not supported."),
                      SimpleNamespace(type="text", text=json.dumps({'found': 'no', 'page_no': 0, 'paragraph': ''})),
                      SimpleNamespace(type="tool_use", id="synthetic", name="unused", input={}),
                      SimpleNamespace(text="missing block type"),
                      SimpleNamespace(type="text", text=None)):
            client = client_for(VALID)
            client.messages.create.return_value.content.append(extra)
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                agent.judge_control(client, POLICY, {'id': 'C1'})


class InputAndCli(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.controls = self.root / 'controls.json'
        self.controls.write_text(json.dumps([{'id': 'C1', 'what': 'Review access'}, {'id': 'C2', 'what': 'Review access'}]))
        self.output = self.root / 'out.json'
        self.args = ['--controls', str(self.controls), '--policy', 'synthetic.pdf', '--output', str(self.output)]

    def test_missing_key_does_not_construct_provider_or_create_output(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(agent.anthropic, 'Anthropic') as constructor, \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(agent.main(self.args), 2)
        constructor.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_controls_require_a_nonempty_array_of_unique_identified_objects(self):
        for value in ([], {}, {'controls': {}}, [None], [{'id': ''}], [{'id': 'same'}, {'id': 'same'}]):
            self.controls.write_text(json.dumps(value))
            with self.subTest(value=value), self.assertRaises(ValueError):
                agent.load_controls(str(self.controls))

    def test_invalid_input_does_not_construct_provider_or_replace_output(self):
        self.controls.write_text('[]')
        self.output.write_text('previous output')
        with mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'synthetic-only'}), \
                mock.patch.object(agent.anthropic, 'Anthropic') as constructor, \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(agent.main(self.args), 2)
        constructor.assert_not_called()
        self.assertEqual(self.output.read_text(), 'previous output')

    def test_invalid_or_encrypted_pdf_is_incomplete_before_provider(self):
        from pdfminer.pdfparser import PDFSyntaxError
        from pdfminer.pdfdocument import PDFPasswordIncorrect
        for error in (PDFSyntaxError, PDFPasswordIncorrect):
            with self.subTest(error=error.__name__), \
                    mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'synthetic-only'}), \
                    mock.patch.object(agent, 'build_paged_policy_text', side_effect=error('synthetic sensitive marker')), \
                    mock.patch.object(agent.anthropic, 'Anthropic') as constructor, \
                    contextlib.redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(agent.main(self.args), 2)
            constructor.assert_not_called()
            self.assertFalse(self.output.exists())
            self.assertNotIn('synthetic sensitive marker', stderr.getvalue())

    def test_provider_failure_marks_remaining_controls_without_more_requests(self):
        client = client_for(VALID)
        client.messages.create.side_effect = agent.anthropic.AnthropicError('synthetic sensitive exception')
        capture = io.StringIO()
        with mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'synthetic-only'}), \
                mock.patch.object(agent, 'build_paged_policy_text', return_value=POLICY), \
                mock.patch.object(agent.anthropic, 'Anthropic', return_value=client) as constructor, \
                contextlib.redirect_stdout(capture):
            self.assertEqual(agent.main(self.args), 2)
        self.assertEqual(client.messages.create.call_count, 1)
        self.assertEqual(constructor.call_args.kwargs['max_retries'], 0)
        records = json.loads(self.output.read_text())
        self.assertEqual([r['control_id'] for r in records], ['C1', 'C2'])
        self.assertTrue(all(r['found'] == 'error' for r in records))
        self.assertNotIn('synthetic sensitive exception', capture.getvalue() + self.output.read_text())

    def test_malformed_response_stays_error_with_matching_input_ids(self):
        client = client_for(VALID | {'control_id': 'forged'})
        with mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'synthetic-only'}), \
                mock.patch.object(agent, 'build_paged_policy_text', return_value=POLICY), \
                mock.patch.object(agent.anthropic, 'Anthropic', return_value=client), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(agent.main(self.args), 2)
        records = json.loads(self.output.read_text())
        self.assertEqual([r['control_id'] for r in records], ['C1', 'C2'])
        self.assertTrue(all(r['found'] == 'error' for r in records))

    def test_multi_block_reply_is_error_for_every_original_control(self):
        client = client_for(VALID)
        client.messages.create.return_value.content.append(SimpleNamespace(type="tool_use", name="unused"))
        with mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'synthetic-only'}), \
                mock.patch.object(agent, 'build_paged_policy_text', return_value=POLICY), \
                mock.patch.object(agent.anthropic, 'Anthropic', return_value=client), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(agent.main(self.args), 2)
        records = json.loads(self.output.read_text())
        self.assertEqual([r['control_id'] for r in records], ['C1', 'C2'])
        self.assertTrue(all(r['found'] == 'error' for r in records))

    def test_textless_pdf_is_not_assessed(self):
        pdf = mock.MagicMock()
        pdf.__enter__.return_value.pages = [SimpleNamespace(extract_text=lambda: '')]
        with mock.patch.object(agent.pdfplumber, 'open', return_value=pdf), self.assertRaises(ValueError):
            agent.build_paged_policy_text('synthetic.pdf')


if __name__ == '__main__':
    unittest.main()
