# -*- coding: utf-8 -*-
"""文件解析：PDF / Excel / CSV → 文本。"""
import csv
from pathlib import Path


def pdf_to_text(path: str) -> str:
    import pdfplumber

    pages = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            t = page.extract_text() or ""
            if t.strip():
                pages.append(t)
    text = "\n".join(pages).strip()
    if not text:
        raise ValueError("PDF 未提取到文本（可能是扫描件）；请改用截图 + 多模态 LLM，或人工录入")
    return text


def excel_to_text(path: str) -> str:
    p = Path(path)
    if p.suffix.lower() == ".csv":
        lines = []
        with open(path, newline="", encoding="utf-8-sig", errors="replace") as f:
            for row in csv.reader(f):
                cells = [c.strip() for c in row if c and c.strip()]
                if not cells:
                    continue
                lines.append(cells[0] if len(cells) == 1 else f"{cells[0]}：{' / '.join(cells[1:])}")
        if not lines:
            raise ValueError("CSV 为空")
        return "\n".join(lines)

    from openpyxl import load_workbook

    lines = []
    wb = load_workbook(path, read_only=True, data_only=True)
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
            if not cells:
                continue
            lines.append(cells[0] if len(cells) == 1 else f"{cells[0]}：{' / '.join(cells[1:])}")
    wb.close()
    if not lines:
        raise ValueError("Excel 未读取到内容")
    return "\n".join(lines)
