import io
import re
import unicodedata

from pypdf import PdfReader


def normalize_pdf_page(text):
    """Normalize extracted PDF text without joining unrelated paragraphs."""
    text = unicodedata.normalize('NFKC', text or '')
    text = text.replace('\u00ad', '')
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub(r'-\s*\n\s*', '', text)
    text = re.sub(r'[ \t]+', ' ', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    text = re.sub(r'(?<!\n)\n(?!\n)', ' ', text)
    return text.strip()


def extract_pdf_text(file_bytes):
    """Extract PDF text with page markers for precise document retrieval."""
    reader = PdfReader(io.BytesIO(file_bytes))
    pages = []
    for page_number, page in enumerate(reader.pages, start=1):
        try:
            page_text = page.extract_text(extraction_mode='layout')
        except TypeError:
            page_text = page.extract_text()
        page_text = normalize_pdf_page(page_text)
        if page_text:
            pages.append(f'[Page {page_number}]\n{page_text}')
    return '\n\n'.join(pages)
