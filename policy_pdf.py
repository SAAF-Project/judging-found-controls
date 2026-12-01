"""Extract physical PDF page text for bound and ordinary judging."""

from collections.abc import Sequence
from typing import BinaryIO

import pdfplumber

from handoff_input import ReviewLimitError

MAX_POLICY_PAGES = 32
MAX_PROMPT_BYTES = 64 * 1024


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
