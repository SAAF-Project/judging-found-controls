"""Synthetic CLI tests with real SDK parsing and in-process HTTP transports."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import anthropic
from fpdf import FPDF
import httpx
import httpx2
import openai

import agent

QUOTE = 'Access must be reviewed.'
VALID = {'found': 'yes', 'page_no': 1, 'paragraph': QUOTE}
CONTROLS = [{'id': 'C1', 'what': 'Review access'}, {'id': 'C2', 'what': 'Review access'}]
ANTHROPIC_SDK = anthropic.Anthropic
OPENAI_SDK = openai.OpenAI
ANTHROPIC_HTTP_CLIENT = anthropic.DefaultHttpxClient
OPENAI_HTTP_CLIENT = openai.DefaultHttpxClient


def anthropic_reply(stop_reason='end_turn', blocks=None):
    if blocks is None:
        blocks = [{'type': 'text', 'text': json.dumps(VALID)}]
    return {
        'type': 'message', 'id': 'msg_synthetic', 'role': 'assistant', 'model': 'fixture',
        'stop_sequence': None, 'stop_reason': stop_reason, 'content': blocks,
        'usage': {'input_tokens': 10, 'output_tokens': 10},
    }


def compatible_reply(finish_reason='stop', message_fields=None):
    return {
        'object': 'chat.completion', 'id': 'chatcmpl-synthetic', 'created': 1, 'model': 'fixture',
        'choices': [{
            'index': 0, 'finish_reason': finish_reason,
            'message': {
                'role': 'assistant', 'content': json.dumps(VALID), **(message_fields or {}),
            },
        }],
    }


class CapturedProviderRequests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        controls = root / 'controls.json'
        controls.write_text(json.dumps(CONTROLS))
        policy = root / 'policy.pdf'
        document = FPDF()
        document.add_page()
        document.set_font('Helvetica', size=12)
        document.multi_cell(0, 8, f'--- PAGE 3 ---\n{QUOTE}')
        document.add_page()
        document.add_page()
        document.multi_cell(0, 8, 'Unrelated retention requirement.')
        document.output(str(policy))
        self.output = root / 'verdicts.json'
        self.args = ['--controls', str(controls), '--policy', str(policy), '--output', str(self.output)]

    def run_cli(self, replies, env, options=(), http_status=200, response_headers=None):
        calls = []
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.ExitStack() as stack:
            def transport(client_type, http, **kwargs):
                def handle(request):
                    calls.append(request)
                    return http.Response(
                        http_status, json=replies[len(calls) - 1], headers=response_headers,
                    )

                return stack.enter_context(client_type(transport=http.MockTransport(handle), **kwargs))

            def construct(sdk, **kwargs):
                self.assertEqual(kwargs['max_retries'], 0)
                self.assertEqual(kwargs['timeout'], 60.0)
                self.assertIn('http_client', kwargs)
                return sdk(**kwargs)

            stack.enter_context(mock.patch.dict(os.environ, env, clear=True))
            stack.enter_context(mock.patch.object(
                anthropic, 'DefaultHttpxClient',
                side_effect=lambda **kw: transport(ANTHROPIC_HTTP_CLIENT, httpx2, **kw),
            ))
            stack.enter_context(mock.patch.object(
                openai, 'DefaultHttpxClient',
                side_effect=lambda **kw: transport(OPENAI_HTTP_CLIENT, httpx, **kw),
            ))
            stack.enter_context(mock.patch.object(
                anthropic, 'Anthropic', side_effect=lambda **kw: construct(ANTHROPIC_SDK, **kw),
            ))
            stack.enter_context(mock.patch.object(
                openai, 'OpenAI', side_effect=lambda **kw: construct(OPENAI_SDK, **kw),
            ))
            stack.enter_context(contextlib.redirect_stdout(stdout))
            stack.enter_context(contextlib.redirect_stderr(stderr))
            result = agent.main([*self.args, *options])
        return result, calls, stdout.getvalue() + stderr.getvalue()

    def assert_verdicts(self, values):
        records = json.loads(self.output.read_text())
        self.assertEqual([record['control_id'] for record in records], ['C1', 'C2'])
        self.assertEqual([record['found'] for record in records], values)
        return records

    def assert_payload(self, calls, model):
        self.assertEqual(len(calls), 2)
        for request, control in zip(calls, CONTROLS):
            body = json.loads(request.content)
            self.assertEqual(body['model'], model)
            self.assertEqual(body['max_tokens'], 512)
            self.assertEqual(body['messages'][-1]['role'], 'user')
            self.assertEqual(json.loads(body['messages'][-1]['content']), {
                'control': control,
                'policy_pages': [
                    {'page_no': 1, 'text': f'--- PAGE 3 ---\n{QUOTE}'},
                    {'page_no': 2, 'text': ''},
                    {'page_no': 3, 'text': 'Unrelated retention requirement.'},
                ],
            })

    def test_default_anthropic_preserves_all_text_blocks(self):
        reply = anthropic_reply(blocks=[
            {'type': 'text', 'text': '{"found":"yes",'},
            {'type': 'text', 'text': json.dumps(VALID).split(', ', 1)[1]},
        ])
        result, calls, _ = self.run_cli(
            [reply, reply], {'ANTHROPIC_API_KEY': 'synthetic-key', 'OPENAI_API_KEY': 'unused-key'},
        )
        self.assertEqual(result, 0)
        self.assert_payload(calls, 'claude-sonnet-4-6')
        self.assertTrue(all(str(req.url) == 'https://api.anthropic.com/v1/messages' for req in calls))
        self.assert_verdicts(['yes', 'yes'])

    def test_openai_selection_and_defaults_are_explicit(self):
        reply = compatible_reply()
        result, calls, _ = self.run_cli(
            [reply, reply], {'AGENT_PROVIDER': 'openai', 'OPENAI_API_KEY': 'synthetic-key'},
        )
        self.assertEqual(result, 0)
        self.assert_payload(calls, 'gpt-4o-mini')
        self.assertTrue(all(str(req.url) == 'https://api.openai.com/v1/chat/completions' for req in calls))
        self.assert_verdicts(['yes', 'yes'])

    def test_cli_overrides_environment_for_selected_compatible_backend(self):
        reply = compatible_reply()
        result, calls, _ = self.run_cli(
            [reply, reply],
            {
                'AGENT_PROVIDER': 'anthropic', 'AGENT_MODEL': 'unused-model',
                'OPENAI_API_KEY': 'unused-key', 'OPENAI_BASE_URL': 'https://unused.invalid/v1',
            },
            ['--provider', 'openai', '--model', 'explicit-model', '--api-key', 'explicit-key',
             '--base-url', 'https://controlled.invalid/v1'],
        )
        self.assertEqual(result, 0)
        self.assert_payload(calls, 'explicit-model')
        for request in calls:
            self.assertEqual(str(request.url), 'https://controlled.invalid/v1/chat/completions')
            self.assertEqual(request.headers['Authorization'], 'Bearer explicit-key')
        self.assert_verdicts(['yes', 'yes'])

    def test_ollama_uses_its_own_defaults_and_configuration(self):
        reply = compatible_reply()
        result, calls, _ = self.run_cli(
            [reply, reply],
            {
                'AGENT_MODEL': 'llama3.1', 'OPENAI_API_KEY': 'unused-key',
                'OPENAI_ADMIN_KEY': 'unused-admin', 'OPENAI_ORG_ID': 'unused-org',
                'OPENAI_PROJECT_ID': 'unused-project', 'OPENAI_BASE_URL': 'https://unused.invalid/v1',
            },
            ['--provider', 'ollama'],
        )
        self.assertEqual(result, 0)
        self.assert_payload(calls, 'llama3.1')
        for request in calls:
            self.assertEqual(str(request.url), 'http://localhost:11434/v1/chat/completions')
            self.assertEqual(request.headers['Authorization'], 'Bearer ollama')
            self.assertNotIn('OpenAI-Organization', request.headers)
            self.assertNotIn('OpenAI-Project', request.headers)
        self.assert_verdicts(['yes', 'yes'])

    def test_bad_configuration_never_switches_provider_or_replaces_output(self):
        cases = [
            ({'OPENAI_API_KEY': 'unused-key'}, 'ANTHROPIC_API_KEY'),
            ({'AGENT_PROVIDER': 'openai', 'ANTHROPIC_API_KEY': 'unused-key'}, 'OPENAI_API_KEY'),
            ({'AGENT_PROVIDER': 'ollama'}, 'A model is required'),
            ({'AGENT_PROVIDER': 'synthetic-sensitive-provider-name'}, 'Unsupported provider'),
            ({
                'AGENT_PROVIDER': 'ollama', 'AGENT_MODEL': 'llama3.1',
                'OPENAI_CUSTOM_HEADERS': 'X-Unused: synthetic-sensitive-header',
            }, 'Unset OPENAI_CUSTOM_HEADERS'),
            ({
                'AGENT_PROVIDER': 'openai', 'OPENAI_API_KEY': 'fake-key',
                'OPENAI_BASE_URL': 'https://host.invalid:synthetic-sensitive-url/',
            }, 'Provider could not be configured'),
        ]
        self.output.write_text('previous output')
        for env, message in cases:
            with self.subTest(message=message):
                result, calls, log = self.run_cli([], env)
                self.assertEqual(result, 2)
                self.assertEqual(calls, [])
                self.assertEqual(self.output.read_text(), 'previous output')
                self.assertIn(message, log)
                self.assertNotIn('synthetic-sensitive-', log)

    def test_openai_and_ollama_refuse_incomplete_replies(self):
        valid_reply = compatible_reply()
        duplicate_choices = compatible_reply()
        duplicate_choices['choices'].append(duplicate_choices['choices'][0] | {'index': 1})
        no_completion = compatible_reply()
        del no_completion['choices'][0]['finish_reason']
        replies = [
            no_completion, compatible_reply(None), compatible_reply('length'),
            compatible_reply('content_filter'), compatible_reply('tool_calls'), duplicate_choices,
            valid_reply | {'choices': []},
            compatible_reply(message_fields={'content': None}),
            compatible_reply(message_fields={'refusal': 'synthetic hidden refusal'}),
            compatible_reply(message_fields={'tool_calls': [{
                'id': 'synthetic', 'type': 'function',
                'function': {'name': 'unused', 'arguments': '{}'},
            }]}),
            compatible_reply(message_fields={'function_call': {'name': 'unused', 'arguments': '{}'}}),
        ]
        for provider in ('openai', 'ollama'):
            for index, reply in enumerate(replies):
                with self.subTest(provider=provider, case=index):
                    result, calls, log = self.run_cli(
                        [reply, valid_reply],
                        {'AGENT_PROVIDER': provider, 'AGENT_MODEL': 'fixture', 'OPENAI_API_KEY': 'fake-key'},
                    )
                    self.assertEqual(result, 2)
                    self.assertEqual(len(calls), 2)
                    records = self.assert_verdicts(['error', 'yes'])
                    self.assertNotIn('synthetic hidden refusal', json.dumps(records) + log)

    def test_anthropic_truncation_cannot_hide_behind_valid_json(self):
        result, calls, _ = self.run_cli(
            [anthropic_reply('max_tokens'), anthropic_reply()], {'ANTHROPIC_API_KEY': 'fake-key'},
        )
        self.assertEqual(result, 2)
        self.assertEqual(len(calls), 2)
        self.assert_verdicts(['error', 'yes'])

    def test_both_compatible_routes_preserve_physical_page_checks(self):
        for provider in ('openai', 'ollama'):
            for found in ('yes', 'no'):
                bad = compatible_reply(message_fields={'content': json.dumps(
                    VALID | {'found': found, 'page_no': 3},
                )})
                with self.subTest(provider=provider, found=found):
                    result, _, _ = self.run_cli(
                        [bad, compatible_reply()],
                        {'AGENT_PROVIDER': provider, 'AGENT_MODEL': 'fixture', 'OPENAI_API_KEY': 'fake-key'},
                    )
                    self.assertEqual(result, 2)
                    records = self.assert_verdicts(['error', 'yes'])
                    self.assertEqual([record['page_no'] for record in records], [0, 1])

    def test_provider_failure_stops_requests_without_echoing_response(self):
        for provider in ('anthropic', 'openai', 'ollama'):
            with self.subTest(provider=provider):
                marker = 'synthetic-sensitive-provider-error'
                result, calls, log = self.run_cli(
                    [{'error': {'message': marker}}],
                    {
                        'AGENT_PROVIDER': provider, 'AGENT_MODEL': 'fixture',
                        'OPENAI_API_KEY': 'fake-key', 'ANTHROPIC_API_KEY': 'fake-key',
                    },
                    http_status=503,
                )
                self.assertEqual(result, 2)
                self.assertEqual(len(calls), 1)
                records = self.assert_verdicts(['error', 'error'])
                self.assertTrue(all('Provider failure' in record['paragraph'] for record in records))
                self.assertNotIn(marker, json.dumps(records) + log)

    def test_provider_redirect_is_refused_without_resending_input(self):
        for provider in ('anthropic', 'openai', 'ollama'):
            with self.subTest(provider=provider):
                redirect_target = 'https://redirected.invalid/other-provider'
                result, calls, log = self.run_cli(
                    [{'message': 'redirect'}],
                    {
                        'AGENT_PROVIDER': provider, 'AGENT_MODEL': 'fixture',
                        'OPENAI_API_KEY': 'fake-key', 'ANTHROPIC_API_KEY': 'fake-key',
                    },
                    http_status=307, response_headers={'Location': redirect_target},
                )
                self.assertEqual(result, 2)
                self.assertEqual(len(calls), 1)
                self.assertNotEqual(str(calls[0].url), redirect_target)
                self.assert_verdicts(['error', 'error'])
                self.assertNotIn(redirect_target, log)

    def test_legacy_smokes_pin_mocked_anthropic_despite_ambient_openai(self):
        root = Path(self.temp.name)
        sources = Path(__file__).resolve().parent
        scripts = root / 'tests'
        scripts.mkdir()
        (root / 'samples').mkdir()
        shutil.copyfile(sources.parent / 'samples' / 'sample_controls.json',
                        root / 'samples' / 'sample_controls.json')
        names = ('create_sample_pdf.py', 'run_agent_mocked.py', 'test_error_handling.py')
        for name in names:
            shutil.copyfile(sources / name, scripts / name)
        with contextlib.chdir(root), \
                mock.patch.dict(os.environ, {'AGENT_PROVIDER': 'openai', 'OPENAI_API_KEY': 'unused'}, clear=True), \
                mock.patch.object(openai, 'OpenAI', side_effect=AssertionError('Unexpected peer SDK')) as peer, \
                mock.patch.object(sys, 'argv', ['smoke-test']), mock.patch.object(sys, 'path', sys.path[:]), \
                contextlib.redirect_stdout(io.StringIO()):
            for name in names:
                runpy.run_path(str(scripts / name), run_name='__main__')
        peer.assert_not_called()


if __name__ == '__main__':
    unittest.main()
