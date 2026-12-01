"""Run native PDF extraction in a Linux process with bounded resources."""

from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from stat import S_ISREG
import subprocess
import sys
from tempfile import TemporaryFile

MAX_ADDRESS_SPACE = 512 * 1024 * 1024
MAX_OUTPUT_BYTES = 512 * 1024
CPU_LIMIT_SECONDS = (3, 4)
WALL_TIMEOUT_SECONDS = 10
PROTOCOL_VERSION = 1


def require_linux():
    from handoff_input import ReviewLimitError

    if sys.platform != 'linux':
        raise ReviewLimitError('Isolated PDF parsing requires Linux resource limits')


def parse_isolated_pdf(source: BytesIO):
    """Parse the same verified bytes the caller read, without opening a PDF path."""
    from handoff_input import MAX_POLICY_BYTES, ReviewLimitError

    require_linux()
    raw = source.read(MAX_POLICY_BYTES + 1)
    if len(raw) > MAX_POLICY_BYTES:
        raise ReviewLimitError('Isolated PDF input exceeds its byte limit')
    if not Path(sys.executable).is_absolute():
        raise ReviewLimitError('Could not locate the trusted Python interpreter')
    worker = Path(__file__).resolve()
    try:
        with TemporaryFile(mode='w+b') as output:
            result = subprocess.run(
                [sys.executable, '-I', '-B', str(worker)],
                input=raw,
                stdout=output,
                stderr=subprocess.DEVNULL,
                env={},
                cwd=worker.parent,
                close_fds=True,
                timeout=WALL_TIMEOUT_SECONDS,
                check=False,
            )
            if result.returncode:
                raise ReviewLimitError('Isolated PDF worker could not complete within its limits')
            output.seek(0)
            response = output.read(MAX_OUTPUT_BYTES + 1)
    except subprocess.TimeoutExpired:
        raise ReviewLimitError('Isolated PDF worker exceeded its wall-clock limit') from None
    except OSError:
        raise ReviewLimitError('Isolated PDF worker could not be started or read') from None
    if len(response) >= MAX_OUTPUT_BYTES:
        raise ReviewLimitError('Isolated PDF response reached its byte limit')
    return _decode_response(response, sha256(raw).hexdigest())


def _decode_response(response, expected_sha256):
    from handoff_input import ReviewLimitError, unique_json_object
    from policy_pdf import MAX_POLICY_PAGES, MAX_PROMPT_BYTES, PagedPolicyText

    try:
        payload = json.loads(response.decode('ascii'), object_pairs_hook=unique_json_object)
        if (not isinstance(payload, dict) or payload.keys() != {'version', 'pdf_sha256', 'pages'}
                or type(payload['version']) is not int or payload['version'] != PROTOCOL_VERSION
                or payload['pdf_sha256'] != expected_sha256
                or not isinstance(payload['pages'], list)
                or not 1 <= len(payload['pages']) <= MAX_POLICY_PAGES):
            raise ValueError
        pages = []
        for number, item in enumerate(payload['pages'], 1):
            if (not isinstance(item, dict) or item.keys() != {'page_no', 'text'}
                    or type(item['page_no']) is not int or item['page_no'] != number
                    or not isinstance(item['text'], str)):
                raise ValueError
            pages.append(item['text'])
        if (not any(page.strip() for page in pages)
                or sum(len(page.encode('utf-8')) for page in pages) > MAX_PROMPT_BYTES):
            raise ValueError
    except (ValueError, RecursionError):
        raise ReviewLimitError('Isolated PDF worker response failed validation') from None
    return PagedPolicyText(pages)


def _install_limits(stdout_fd):
    import resource

    if sys.platform != 'linux' or not S_ISREG(os.fstat(stdout_fd).st_mode):
        raise OSError('Linux limits and a regular stdout descriptor are required')
    limits = {
        resource.RLIMIT_CORE: (0, 0),
        resource.RLIMIT_AS: (MAX_ADDRESS_SPACE, MAX_ADDRESS_SPACE),
        resource.RLIMIT_CPU: CPU_LIMIT_SECONDS,
        resource.RLIMIT_FSIZE: (MAX_OUTPUT_BYTES, MAX_OUTPUT_BYTES),
    }
    for kind, (soft, hard) in limits.items():
        inherited_soft, inherited_hard = resource.getrlimit(kind)
        if inherited_soft != resource.RLIM_INFINITY:
            soft = min(soft, inherited_soft)
        if inherited_hard != resource.RLIM_INFINITY:
            hard = min(hard, inherited_hard)
        resource.setrlimit(kind, (min(soft, hard), hard))


def _worker_main():
    try:
        if len(sys.argv) != 1 or not sys.flags.isolated or not sys.dont_write_bytecode:
            return 2
        _install_limits(sys.stdout.fileno())
        # -I drops the script directory; restore only this trusted source directory.
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from handoff_input import MAX_POLICY_BYTES
        from policy_pdf import build_paged_policy_text

        raw = sys.stdin.buffer.read(MAX_POLICY_BYTES + 1)
        if len(raw) > MAX_POLICY_BYTES:
            return 2
        policy = build_paged_policy_text(BytesIO(raw), bounded=True)
        response = json.dumps({
            'version': PROTOCOL_VERSION,
            'pdf_sha256': sha256(raw).hexdigest(),
            'pages': [{'page_no': number, 'text': text} for number, text in enumerate(policy.pages, 1)],
        }, ensure_ascii=True, separators=(',', ':')).encode('ascii')
        if len(response) >= MAX_OUTPUT_BYTES:
            return 2
        sys.stdout.buffer.write(response)
        sys.stdout.buffer.flush()
        return 0
    except Exception:
        # Keep parser messages and source contents out of parent diagnostics.
        return 2


if __name__ == '__main__':
    sys.exit(_worker_main())
