"""Single-page blue layout. All content comes from the same blocks as Markdown."""
from __future__ import annotations

import re
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from .config import configured_path

W, H = A4
LEFT = 32
RIGHT = W - LEFT
SPAN = RIGHT - LEFT
BLUE, INK, GRAY = "#235983", "#1e2c3a", "#45596b"
FONT, BOLD = "CareerCN", "CareerCNBold"
MEASURE = re.compile(r"(\d+(?:[.,:×]\d+)* *(?:MB|KB|秒|件|个中文概念页|个概念页|路并发|处命中|个 JSON 文件|档产品)|HTTP \d{3})")


def _fonts():
    directory = configured_path("resume_fonts", "../private/archives/pre-integration/upstream/lapis-cv/fonts")
    for name, weight in ((FONT, "Regular"), (BOLD, "Bold")):
        if name not in pdfmetrics.getRegisteredFontNames():
            font = directory / ("SourceHanSansCN-" + weight + ".ttf")
            if not font.is_file():
                raise ValueError("找不到思源黑体，请检查 resume_fonts 目录 " + str(directory))
            pdfmetrics.registerFont(TTFont(name, str(font)))


def _width(value, size, bold=False):
    return pdfmetrics.stringWidth(value, BOLD if bold else FONT, size)


def _width_rich(value, size):
    return sum(_width(t, size, i % 2 == 1) for i, t in enumerate(MEASURE.split(value)))


def _wrap(value, first, rest, size):
    # Keep Latin terms, decimals, units and closing punctuation with their word.
    pattern = r"(?:" + MEASURE.pattern + r"|[A-Za-z0-9_]+(?:[.,:/+×-][A-Za-z0-9_]+)*%?|[《（“「]?[^《（“「])[，：。！？、；”）》」]*"
    tokens = [m[0] for m in re.finditer(pattern, value)]
    lines, current, width, used = [], "", first, 0
    for token in tokens:
        if used + _width_rich(token, size) > width:
            if not current:
                raise ValueError("单个词超宽，请精简内容")
            lines.append(current.rstrip())
            current, width, used = "", rest, 0
        if not current:
            token = token.lstrip()
        current += token
        used += _width_rich(token, size)
    if current:
        lines.append(current.rstrip())
    if "".join(value.split()) != "".join("".join(lines).split()):
        raise ValueError("分行后文字不完整")
    return lines


def _layout(blocks, size, leading, gap):
    ops, y = [], H - 24

    def text(value, x, baseline, pt, bold=False, color=INK, right=False, url=None):
        if not value:
            return
        span = _width(value, pt, bold)
        x = x - span if right else x
        if x < LEFT - .1 or x + span > RIGHT + .1:
            raise ValueError("内容超出版心，请精简 " + value[:15])
        ops.append((value, x, baseline, pt, bold, color, url))

    def pair(first, last, base, pt, subpt, color, other=GRAY):
        if _width(first, pt, True) + _width(last, subpt) + 12 > SPAN:
            raise ValueError("同行标题和日期过长")
        text(first, LEFT, base, pt, True, color)
        text(last, RIGHT, base, subpt, color=other, right=True)

    def one(kind):
        return next(b["text"] for b in blocks if b["kind"] == kind)

    ops.append((0, H - 58, W, 58, BLUE))
    target = one("target")
    title_size = 13
    while title_size > 9 and _width(target, title_size) > SPAN - _width(one("title"), 23, True) - 15:
        title_size -= .5
    pair(one("title"), target, H - 39, 23, title_size, "#ffffff", "#ffffff")
    y = H - 74
    contact, available = one("contact"), one("availability")
    small = 9.1
    if _width(contact, small) + _width(available, small) + 12 > SPAN:
        raise ValueError("联系方式与实习安排过长")
    text(contact, LEFT, y, small, color=GRAY)
    text(available, RIGHT, y, small, color=GRAY, right=True)
    y -= 14
    x = LEFT
    for block in blocks:
        if block["kind"] == "link":
            text(block["text"], x, y, 8.9, color=BLUE, url=block["url"])
            x += _width(block["text"], 8.9) + 21
    y -= 4
    first = True
    for block in blocks:
        kind, value = block["kind"], block["text"]
        if kind == "heading":
            y -= 24 + gap
            ops.extend([(LEFT, y, SPAN, 19, "#ecf3f9"), (LEFT, y, 3, 19, BLUE)])
            text(value, LEFT + 9, y + 5.5, 11.1, True, BLUE)
            y -= 5 + gap / 2
        elif kind in {"school", "project"}:
            if kind == "project" and not first:
                y -= 6 + gap
            title, _, date = value.partition("　")
            pair(title, date, y - 11, 11.2, 9.2, BLUE)
            first = False if kind == "project" else first
            y -= 14 + gap / 2
        elif kind in {"course", "meta"}:
            text(value, LEFT, y - 9, 9.25, color=GRAY)
            y -= 13 + gap / 2
        elif kind in {"skill", "bullet"}:
            label, _, body = value.partition("　")
            bullet = kind == "bullet"
            inset = LEFT + (11 if bullet else 0)
            if bullet:
                text("•", LEFT, y - size, size, True, BLUE)
            text(label, inset, y - size, size, True)
            start = inset + _width(label, size, True) + 6
            for i, line in enumerate(_wrap(body, RIGHT - start, RIGHT - inset, size)):
                cursor = start if not i else inset
                for index, part in enumerate(MEASURE.split(line)):
                    highlight = index % 2 == 1
                    text(part, cursor, y - size, size, highlight, BLUE if highlight else INK)
                    cursor += _width(part, size, highlight)
                y -= leading
            y -= gap if bullet else gap / 2
    return ops, y


def render(blocks: list[dict], output: Path) -> dict:
    from .pdf import inspect_pdf
    _fonts()
    for size, leading, gap in [(11.2, 17.8, 4), (11, 17.1, 3.6), (10.8, 16.6, 3.2),
                               (10.6, 16.1, 2.9), (10.5, 15.6, 2.5), (10.3, 15, 2.3),
                               (10.1, 14.6, 2.1), (10, 14.2, 2), (9.8, 13.6, 1.8)]:
        ops, bottom = _layout(blocks, size, leading, gap)
        if bottom >= 27:
            break
    else:
        raise ValueError("已审核项目超出单页，请调整方向选材，不截断正文")
    pdf = Canvas(str(output), pagesize=A4, pageCompression=1, invariant=1)
    pdf.setTitle(blocks[0]["text"] + " - " + blocks[1]["text"])
    pdf.setAuthor(blocks[0]["text"])
    for op in ops:
        if len(op) == 5:
            x, y, width, height, color = op
            pdf.setFillColor(HexColor(color))
            pdf.rect(x, y, width, height, fill=1, stroke=0)
        else:
            value, x, y, pt, bold, color, url = op
            pdf.setFont(BOLD if bold else FONT, pt)
            pdf.setFillColor(HexColor(color))
            pdf.drawString(x, y, value)
            if url:
                pdf.linkURL(url, (x, y-2, x+_width(value, pt), y+pt), relative=0, thickness=0)
    pdf.save()
    actual = inspect_pdf(output)
    flat = "".join(actual["text"].split())
    if (actual["page_count"] != 1 or "\ufffd" in flat or "\x00" in flat or
            any("".join(b["text"].split()) not in flat for b in blocks)):
        raise ValueError("PDF 回读缺失正文或页面异常")
    return {"renderer": "reportlab-single-page", "font": "Source Han Sans CN",
            "body_font_size": size, "page_count": 1, "text_verified": True,
            "visual_review": "pending", "bottom_pt": round(bottom, 1)}
