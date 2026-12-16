"""Local DOCX/PDF conversion. No LLM or network requests."""
from io import BytesIO
from pathlib import Path
import os
from html import escape
from .presentation import SECTIONS


def blocks(report):
    refs = {s.id: s for s in report.sources}
    yield "title", report.title, None
    yield "meta", f"{report.date:%Y.%m.%d}  일일 리포트", None
    yield "section", SECTIONS["summary"][0], "summary"
    for item in report.summary:
        yield "body", item, None
    for key, facts in (("updates", report.updates), ("responses", report.responses)):
        yield "section", SECTIONS[key][0], key
        if not facts:
            yield "meta", "이번 수집에서 출처로 확인된 최근 소식이 없습니다.", None
        for fact in facts:
            source = refs[fact.source_id]
            yield "heading", f"{fact.company}: {fact.title}", None
            availability = next((a.status for a in report.agent_catalog if a.name == fact.company), "")
            yield "meta", f"{fact.status}, {availability}, 발행일 {source.published or '미확인'}", None
            yield "body", fact.detail, None
            yield "body", f"변화 포인트: {fact.change}", None
            yield "link", source.title, str(source.url)
    if report.recommendations:
        yield "section", SECTIONS["recommendations"][0], "recommendations"
        yield "meta", "LG전자 생성형 AI 보이스봇 개발을 위한 AI 분석 아이디어이며, 적용 전 검토가 필요합니다.", None
        for idea in report.recommendations:
            yield "heading", f"{idea.priority}  {idea.title}", None
            yield "body", idea.action, None
            if idea.voicebot_example:
                yield "quote", f"발화 예시: {idea.voicebot_example}", None
            if idea.kpi:
                yield "meta", f"측정 지표: {idea.kpi}", None
            for ref in idea.basis_ids:
                yield "link", refs[ref].title, str(refs[ref].url)
    yield "heading", "수집 정보", None
    for agent in report.agent_catalog:
        yield "meta", f"{agent.name}: {agent.status}. {agent.note}", None
        for ref in agent.source_ids[:1]:
            if ref in refs:
                yield "link", refs[ref].title, str(refs[ref].url)
    yield "meta", f"조회 기간: {report.window_start} ~ {report.window_end:%Y-%m-%d %H:%M} KST", None
    for note in report.collection_notes:
        yield "meta", note, None


def to_docx(report):
    from docx import Document
    from docx.shared import Mm, Pt, RGBColor
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.opc.constants import RELATIONSHIP_TYPE
    doc = Document()
    page = doc.sections[0]
    page.page_width, page.page_height = Mm(210), Mm(297)
    page.top_margin = page.bottom_margin = Mm(18)
    page.left_margin = page.right_margin = Mm(19)
    for name, size in (("Normal", 10.5), ("Title", 20), ("Heading 1", 13), ("Heading 2", 11.5)):
        style = doc.styles[name]
        style.font.name = "맑은 고딕"
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string("243447")
        fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
        for attr in ("ascii", "hAnsi", "eastAsia", "cs"):
            fonts.set(qn(f"w:{attr}"), "맑은 고딕")
        for attr in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "csTheme"):
            fonts.attrib.pop(qn(f"w:{attr}"), None)
        style.paragraph_format.space_after = Pt(7)
        style.paragraph_format.line_spacing = 1.35
    for border in doc.styles["Title"].element.xpath("./w:pPr/w:pBdr/w:bottom"):
        border.set(qn("w:val"), "nil")
    for kind, text, extra in blocks(report):
        if kind == "link":
            p = doc.add_paragraph()
            link = OxmlElement("w:hyperlink")
            link.set(qn("r:id"), p.part.relate_to(extra, RELATIONSHIP_TYPE.HYPERLINK, is_external=True))
            run, props = OxmlElement("w:r"), OxmlElement("w:rPr")
            color = OxmlElement("w:color")
            color.set(qn("w:val"), "2C8078")
            props.append(color)
            run.append(props)
            value = OxmlElement("w:t")
            value.text = "출처: " + text
            run.append(value)
            link.append(run)
            p._p.append(link)
            continue
        style = {"title": "Title", "section": "Heading 1", "heading": "Heading 2"}.get(kind, "Normal")
        p = doc.add_paragraph(text, style)
        p.paragraph_format.widow_control = True
        if kind in ("section", "heading"):
            p.paragraph_format.keep_with_next = True
        if kind == "section":
            _, accent, fill, _ = SECTIONS[extra]
            props = p._p.get_or_add_pPr()
            shading = OxmlElement("w:shd")
            shading.set(qn("w:fill"), fill.lstrip("#"))
            props.append(shading)
            borders, left = OxmlElement("w:pBdr"), OxmlElement("w:left")
            for key, value in (("val", "single"), ("sz", "22"), ("space", "8"), ("color", accent.lstrip("#"))):
                left.set(qn("w:" + key), value)
            borders.append(left)
            props.append(borders)
            p.paragraph_format.space_before = Pt(13)
            p.paragraph_format.left_indent = Mm(3)
        if kind == "meta":
            for run in p.runs:
                run.font.size = Pt(9)
                run.font.color.rgb = RGBColor.from_string("667085")
        if kind == "quote":
            p.paragraph_format.left_indent = Mm(5)
    footer = page.footer.paragraphs[0]
    footer.alignment = 2
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    result = BytesIO()
    doc.save(result)
    return result.getvalue()


def _pdf_font():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    candidates = [os.getenv("CUSTOMER_AI_FONT_PATH", ""),
                  str(Path(os.getenv("WINDIR", r"C:\Windows")) / "Fonts" / "malgun.ttf")]
    path = next((Path(p) for p in candidates if p and Path(p).is_file()), None)
    if not path:
        raise ValueError("PDF용 한글 글꼴을 찾지 못했습니다. Windows 맑은 고딕 또는 CUSTOMER_AI_FONT_PATH를 확인하세요.")
    if "CustomerAI-Korean" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("CustomerAI-Korean", str(path)))
    return "CustomerAI-Korean"


def to_pdf(report):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    font = _pdf_font()
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=19*mm, leftMargin=19*mm,
                            topMargin=18*mm, bottomMargin=18*mm, title=report.title)
    normal = ParagraphStyle("body", fontName=font, fontSize=10.5, leading=17,
                            textColor=colors.HexColor("#243447"), spaceAfter=8,
                            wordWrap="CJK", alignment=TA_LEFT, allowWidows=0, allowOrphans=0)
    styles = {
        "body": normal,
        "title": ParagraphStyle("title", parent=normal, fontSize=19, leading=27, spaceAfter=12),
        "heading": ParagraphStyle("heading", parent=normal, fontSize=11.5, leading=18, spaceBefore=9, keepWithNext=True),
        "meta": ParagraphStyle("meta", parent=normal, fontSize=8.5, leading=13, textColor=colors.HexColor("#667085")),
        "quote": ParagraphStyle("quote", parent=normal, leftIndent=10, backColor=colors.HexColor("#F7F9FB"), borderPadding=5),
        "link": ParagraphStyle("link", parent=normal, fontSize=8.5, leading=13, textColor=colors.HexColor("#2C8078")),
    }
    flow = []
    for kind, text, extra in blocks(report):
        safe = escape(text).replace("\n", "<br/>")
        if kind == "section":
            _, accent, fill, _ = SECTIONS[extra]
            style = ParagraphStyle(extra, parent=normal, fontSize=13, leading=20, spaceBefore=14,
                spaceAfter=12, borderColor=colors.HexColor(accent), borderWidth=.7,
                backColor=colors.HexColor(fill), borderPadding=7, keepWithNext=True)
        else:
            style = styles[kind]
        if kind == "link":
            safe = f'<link href="{escape(extra, quote=True)}">출처: {safe}</link>'
        flow.append(Paragraph(safe, style))
    def footer(canvas, document):
        canvas.setFont(font, 8)
        canvas.setFillColor(colors.HexColor("#667085"))
        canvas.drawRightString(A4[0]-19*mm, 10*mm, str(document.page))
    doc.build(flow, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
