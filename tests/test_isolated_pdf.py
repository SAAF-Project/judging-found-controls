"""Verify the opt-in PDF worker with synthetic evidence and offline judging."""

from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from types import SimpleNamespace
import unittest
from unittest import mock

from fpdf import FPDF

import agent
from handoff_input import digest
import isolated_pdf

FIXTURE = Path(__file__).resolve().parent / 'fixtures' / 'isolated-pdf'
PDF_SHA256 = 'b97aa6b99b3430804d2fe6bedc92bdf58690db4194301f0767039836bbef7dbc'
CONTROLS_FILE_SHA256 = 'c11626749c821c6bed9bc336ca58dff59f7da6375ea594f2113945f96507b5ca'
CONTROL_PAYLOAD_SHA256 = '55e1294780cc67f5e02b405b87f3a5b2bbaa78bd8c85313c2bb7a2187f46a7e4'
PAGE_TEXT_SHA256 = 'a27c86cabb7de9ccff066be2f30ae54d7d620dafd47339cd18ec20afb24e0425'


class IsolatedJudging(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(TemporaryDirectory())
        self.scratch = Path(scratch)
        self.output = self.scratch / 'verdicts.json'
        self.args = [
            '--controls', str(FIXTURE / 'controls.json'), '--policy', str(FIXTURE / 'policy.pdf'),
            '--output', str(self.output), '--require-bound-controls', '--isolate-pdf',
        ]
        self.enterContext(mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'synthetic-only'}, clear=True))
        self.native_parser = self.enterContext(mock.patch.object(agent, 'build_paged_policy_text'))

    def assert_refused(self, args=None):
        with mock.patch.object(agent.llm_providers, 'build_client') as factory:
            self.assertEqual(agent.main(args if args is not None else self.args), 2)
        factory.assert_not_called()
        self.native_parser.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_isolate_flag_cannot_enter_ordinary_judging(self):
        args = [arg for arg in self.args if arg != '--require-bound-controls']
        with mock.patch.object(isolated_pdf.subprocess, 'run') as worker:
            self.assert_refused(args)
        worker.assert_not_called()

    def test_unsupported_system_never_attempts_an_in_process_fallback(self):
        with mock.patch.object(isolated_pdf.sys, 'platform', 'darwin'), \
                mock.patch.object(isolated_pdf.subprocess, 'run') as worker:
            self.assert_refused()
        worker.assert_not_called()

    def test_worker_launch_and_failure_do_not_leak_secrets_or_fall_back(self):
        def fail(command, **options):
            self.assertEqual(command, [sys.executable, '-I', '-B', str(Path(isolated_pdf.__file__).resolve())])
            self.assertEqual(options['input'], (FIXTURE / 'policy.pdf').read_bytes())
            self.assertEqual(options['timeout'], 10)
            self.assertEqual(options['env'], {})
            self.assertEqual(options['stderr'], subprocess.DEVNULL)
            self.assertTrue(options['close_fds'])
            self.assertFalse(options.get('shell', False))
            output = os.fstat(options['stdout'].fileno())
            self.assertTrue(stat.S_ISREG(output.st_mode))
            self.assertEqual(stat.S_IMODE(output.st_mode), 0o600)
            return SimpleNamespace(returncode=-9)

        with mock.patch.object(isolated_pdf.sys, 'platform', 'linux'), \
                mock.patch.object(isolated_pdf.subprocess, 'run', side_effect=fail) as worker:
            self.assert_refused()
        worker.assert_called_once()

    def test_timeout_and_unavailable_worker_are_incomplete(self):
        for error in (subprocess.TimeoutExpired('worker', 10), FileNotFoundError('worker')):
            with self.subTest(error=type(error).__name__), \
                    mock.patch.object(isolated_pdf.sys, 'platform', 'linux'), \
                    mock.patch.object(isolated_pdf.subprocess, 'run', side_effect=error):
                self.assert_refused()

    def test_invalid_worker_result_never_configures_provider(self):
        valid_shape = {
            'version': 1, 'pdf_sha256': PDF_SHA256,
            'pages': [{'page_no': 1, 'text': 'Synthetic divergent page text.'}],
        }
        malformed = {
            'missing document': b'',
            'truncated JSON': b'{',
            'non-ASCII protocol': b'\xf1',
            'output at limit': b' ' * isolated_pdf.MAX_OUTPUT_BYTES,
            'output over limit': b' ' * (isolated_pdf.MAX_OUTPUT_BYTES + 1),
            'duplicate key': b'{"version":1,"version":1}',
            'wrong version': json.dumps(valid_shape | {'version': 2}).encode(),
            'boolean version': json.dumps(valid_shape | {'version': True}).encode(),
            'wrong digest': json.dumps(valid_shape | {'pdf_sha256': 'wrong'}).encode(),
            'invalid page type': json.dumps(valid_shape | {'pages': [{'page_no': True, 'text': 'Text'}]}).encode(),
            'out of order page': json.dumps(valid_shape | {'pages': [{'page_no': 2, 'text': 'Text'}]}).encode(),
            'invalid text type': json.dumps(valid_shape | {'pages': [{'page_no': 1, 'text': None}]}).encode(),
            'valid protocol but wrong physical page count': json.dumps(valid_shape).encode(),
            'valid protocol but wrong page texts': json.dumps(valid_shape | {'pages': [
                *valid_shape['pages'], {'page_no': 2, 'text': 'Synthetic later page.'},
            ]}).encode(),
        }
        for scenario, response in malformed.items():
            def emit(*args, **options):
                options['stdout'].write(response)
                return SimpleNamespace(returncode=0)

            with self.subTest(scenario=scenario), \
                    mock.patch.object(isolated_pdf.sys, 'platform', 'linux'), \
                    mock.patch.object(isolated_pdf.subprocess, 'run', side_effect=emit):
                self.assert_refused()

    def test_pinned_producer_fixture_files_match_expected_digests(self):
        self.assertEqual(sha256((FIXTURE / 'policy.pdf').read_bytes()).hexdigest(), PDF_SHA256)
        self.assertEqual(sha256((FIXTURE / 'controls.json').read_bytes()).hexdigest(), CONTROLS_FILE_SHA256)

    @unittest.skipUnless(sys.platform == 'linux', 'requires the native Linux worker')
    def test_textless_pdf_worker_refuses_before_provider(self):
        policy = self.scratch / 'policy.pdf'
        document = FPDF()
        document.add_page()
        document.output(str(policy))
        controls = self.scratch / 'controls.json'
        payload = json.loads((FIXTURE / 'controls.json').read_text())
        del payload['payload_sha256']
        payload['policy'].update(
            sha256=sha256(policy.read_bytes()).hexdigest(), physical_pages=1, page_text_sha256=digest(['']),
        )
        controls.write_text(json.dumps({**payload, 'payload_sha256': digest(payload)}))
        args = ['--controls', str(controls), '--policy', str(policy), *self.args[4:]]
        self.assert_refused(args)

    @unittest.skipUnless(sys.platform == 'linux', 'requires the native Linux worker')
    def test_pinned_producer_fixture_is_judged_in_real_worker(self):
        replies = [
            {'found': 'yes', 'page_no': 1, 'paragraph': 'The reviewer must record access approvals.'},
            {'found': 'yes', 'page_no': 2, 'paragraph': 'The owner must archive each review record.'},
        ]
        client = mock.Mock()
        client.messages.create.side_effect = [
            SimpleNamespace(stop_reason='end_turn', content=[SimpleNamespace(type='text', text=json.dumps(reply))])
            for reply in replies
        ]
        with mock.patch.object(agent.anthropic, 'Anthropic', return_value=client) as factory:
            self.assertEqual(agent.main(self.args), 0)
        factory.assert_called_once()
        self.assertEqual(factory.call_args.kwargs['api_key'], 'synthetic-only')
        self.assertEqual(client.messages.create.call_count, 2)
        self.native_parser.assert_not_called()
        result = json.loads(self.output.read_text())
        self.assertEqual(result['policy_sha256'], PDF_SHA256)
        self.assertEqual(result['policy_page_text_sha256'], PAGE_TEXT_SHA256)
        self.assertEqual(result['controls_payload_sha256'], CONTROL_PAYLOAD_SHA256)
        self.assertEqual(result['verdicts'], [
            {'control_id': 'POL-IAM-001', **replies[0]}, {'control_id': 'POL-IAM-002', **replies[1]},
        ])

    @unittest.skipUnless(sys.platform == 'linux', 'requires Linux resource limits')
    def test_limits_are_observed_and_kernel_refuses_boundary_probes(self):
        # The anonymous memory mapping requests address space without touching or allocating its pages.
        # The file check uses an unlinked temporary descriptor and never writes an oversized file.
        probe = """
import errno
import mmap
import os
import resource
import signal
import sys

sys.path.insert(0, sys.argv[1])
import isolated_pdf

isolated_pdf._install_limits(sys.stdout.fileno())
assert resource.getrlimit(resource.RLIMIT_AS) == (512 * 1024 * 1024,) * 2
assert resource.getrlimit(resource.RLIMIT_CPU) == (3, 4)
assert resource.getrlimit(resource.RLIMIT_FSIZE) == (512 * 1024,) * 2
assert resource.getrlimit(resource.RLIMIT_CORE) == (0, 0)
try:
    with mmap.mmap(-1, 512 * 1024 * 1024):
        raise AssertionError('The kernel allowed the mapping')
except OSError as exc:
    assert exc.errno == errno.ENOMEM
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
try:
    os.ftruncate(sys.stdout.fileno(), 512 * 1024 + 1)
    raise AssertionError('The kernel allowed the file growth')
except OSError as exc:
    assert exc.errno == errno.EFBIG

# The next launch would inherit these pairs from a stricter operator shell.
inherited = {
    resource.RLIMIT_AS: (384 * 1024 * 1024, 512 * 1024 * 1024),
    resource.RLIMIT_CPU: (2, 4),
    resource.RLIMIT_FSIZE: (128 * 1024, 256 * 1024),
    resource.RLIMIT_CORE: (0, 0),
}
for kind, pair in inherited.items():
    resource.setrlimit(kind, pair)
isolated_pdf._install_limits(sys.stdout.fileno())
for kind, pair in inherited.items():
    assert resource.getrlimit(kind) == pair
print('Linux resource limits verified')
"""
        with TemporaryFile(mode='w+b') as output:
            result = subprocess.run(
                [sys.executable, '-I', '-B', '-c', probe, str(Path(isolated_pdf.__file__).resolve().parent)],
                stdout=output, env={}, timeout=10, check=False,
            )
            self.assertEqual(result.returncode, 0)
            output.seek(0)
            self.assertEqual(output.read(512), b'Linux resource limits verified\n')
