from io import BytesIO
from zipfile import ZipFile
from docx import Document
from pypdf import PdfReader
from customer_ai.exports import to_docx, to_pdf
from customer_ai.presentation import SECTIONS


def test_docx_contains_all_sections_and_clickable_sources(sample):
    value = to_docx(sample)
    doc = Document(BytesIO(value))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "수집 정보" not in text
    assert "조회 기간:" not in text
    assert sample.title in text
    for label, *_ in SECTIONS.values():
        assert label in text
    assert sample.recommendations[0].voicebot_example in text
    with ZipFile(BytesIO(value)) as archive:
        assert b"https://example.com/news" in archive.read("word/_rels/document.xml.rels")
        assert b"w:pBdr" in archive.read("word/document.xml")


def test_pdf_korean_text_links_and_page_numbers(sample):
    value = to_pdf(sample)
    pdf = PdfReader(BytesIO(value))
    text = "\n".join(page.extract_text() for page in pdf.pages)
    assert "수집 정보" not in text
    assert "조회 기간:" not in text
    assert sample.title in text
    for label, *_ in SECTIONS.values():
        assert label in text
    assert sample.recommendations[0].voicebot_example in text
    annotations = [a.get_object() for p in pdf.pages for a in p.get("/Annots", [])]
    assert any(a.get("/A", {}).get("/URI") == "https://example.com/news" for a in annotations)
    assert str(len(pdf.pages)) in pdf.pages[-1].extract_text()


def test_long_pdf_splits_across_pages_without_losing_content(sample):
    long = sample.model_copy(deep=True)
    long.updates[0].detail = "고객 AI Agent와 생성형 보이스봇의 대화 처리 흐름을 확인합니다. " * 100
    long.updates[0].change = "마지막 변화 내용 확인"
    pdf = PdfReader(BytesIO(to_pdf(long)))
    assert len(pdf.pages) >= 3
    assert "마지막 변화 내용 확인" in "\n".join(page.extract_text() for page in pdf.pages)
