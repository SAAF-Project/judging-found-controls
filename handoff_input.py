"""Validate the local Policy-to-Controls v1 handoff before any judging call."""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from stat import S_ISREG
from tempfile import TemporaryDirectory

FORMAT = 'saaf.policy-controls.judging.v1'
FIELDS = {'id', 'who', 'what', 'why', 'when', 'where', 'how', 'source_anchor'}
MAX_HANDOFF_BYTES = 512 * 1024
MAX_POLICY_BYTES = 8 * 1024 * 1024
MAX_CONTROLS = 20


class ReviewLimitError(ValueError):
    """The requested bound review is outside its resource envelope."""


def read_review_input(path: Path, max_bytes: int, description: str) -> bytes:
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(descriptor, 'rb') as stream:
        metadata = os.fstat(stream.fileno())
        if not S_ISREG(metadata.st_mode):
            raise ReviewLimitError(f'{description} must be a regular file')
        if metadata.st_size > max_bytes:
            raise ReviewLimitError(f'{description} exceeds {max_bytes} bytes')
        raw = stream.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ReviewLimitError(f'{description} exceeds {max_bytes} bytes')
    return raw


def unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON property')
        result[key] = value
    return result


def digest(data):
    canonical = json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')
    return sha256(canonical).hexdigest()


def is_bound_handoff(data):
    return isinstance(data, dict) and (
        str(data.get('format', '')).startswith('saaf.policy-controls.judging.')
        or data.get('status') == 'draft_controls'
        or {'controls_count', 'policy', 'payload_sha256'} <= data.keys())


def validate_handoff(data, policy_path, page_parser):
    if (not isinstance(data, dict) or data.keys() != {'format', 'status', 'policy', 'controls_count',
                                                      'controls', 'payload_sha256'}
            or data['format'] != FORMAT or data['status'] != 'draft_controls'):
        raise ValueError('Unsupported control handoff format or stage')
    policy = data['policy']
    if (not isinstance(policy, dict) or policy.keys() != {'name', 'sha256', 'physical_pages', 'page_text_sha256'}
            or policy_path.suffix.lower() != '.pdf' or policy.get('name') != policy_path.name
            or type(policy.get('physical_pages')) is not int or policy['physical_pages'] <= 0):
        raise ValueError('Missing or invalid policy binding')
    controls = data['controls']
    if (not isinstance(controls, list) or not controls or type(data['controls_count']) is not int
            or len(controls) != data['controls_count']):
        raise ValueError('Control handoff is incomplete')
    if len(controls) > MAX_CONTROLS:
        raise ReviewLimitError(f'Control handoff exceeds {MAX_CONTROLS} controls')
    body = {key: value for key, value in data.items() if key != 'payload_sha256'}
    if data['payload_sha256'] != digest(body):
        raise ValueError('Control handoff checksum mismatch')
    raw = read_review_input(policy_path, MAX_POLICY_BYTES, 'Policy PDF')
    if policy['sha256'] != sha256(raw).hexdigest():
        raise ValueError('Policy bytes differ from the producer handoff')
    paged_text = page_parser(BytesIO(raw))
    if len(paged_text.pages) != policy['physical_pages']:
        raise ValueError('Physical PDF page count differs')
    if digest(paged_text.pages) != policy['page_text_sha256']:
        raise ValueError('Extracted page text differs from the submitted handoff')
    identifiers = set()
    for control in controls:
        if (not isinstance(control, dict) or control.keys() != FIELDS | {'open_questions', 'source_anchors'}
                or any(not isinstance(control[key], str) or not control[key].strip() for key in FIELDS)
                or not isinstance(control['open_questions'], list)
                or any(not isinstance(value, str) for value in control['open_questions'])
                or control['id'].strip() != control['id'] or control['id'] in identifiers):
            raise ValueError('Each bound control requires a unique ID and complete fields')
        identifiers.add(control['id'])
        validate_anchors(control, paged_text.pages)
    return controls, paged_text


def validate_anchors(control, pages):
    anchors = control['source_anchors']
    if not isinstance(anchors, list) or not anchors:
        raise ValueError('A bound control is missing its source locator')
    descriptions = []
    for item in anchors:
        if (not isinstance(item, dict) or item.keys() != {'page_no', 'quote'}
                or type(item['page_no']) is not int or not 1 <= item['page_no'] <= len(pages)
                or not isinstance(item['quote'], str) or not item['quote'].strip()):
            raise ValueError('Invalid physical citation in the handoff')
        number, quote = item['page_no'], item['quote']
        text = pages[number - 1]
        start = text.find(quote)
        if start == -1 or text.find(quote, start + 1) != -1 or any(
                index != number and quote in page for index, page in enumerate(pages, start=1)):
            raise ValueError('Quoted source must occur exactly once at the declared physical page')
        locator = f'Physical PDF page {number}: {quote}'
        if locator in descriptions:
            raise ValueError('Duplicate physical citation')
        descriptions.append(locator)
    if '; '.join(descriptions) != control['source_anchor']:
        raise ValueError('The text citation differs from the physical source locator')


def publish_verdicts(output: Path, data, results):
    payload = {'format': 'saaf.policy-controls.judging-result.v1', 'policy_sha256': data['policy']['sha256'],
               'policy_page_text_sha256': data['policy']['page_text_sha256'],
               'controls_payload_sha256': data['payload_sha256'], 'verdicts': results}
    with TemporaryDirectory(dir=output.parent) as tmp:
        path = Path(tmp) / 'verdicts.json'
        with path.open('x', encoding='utf-8') as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(payload, stream, indent=2, ensure_ascii=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.link(path, output)
