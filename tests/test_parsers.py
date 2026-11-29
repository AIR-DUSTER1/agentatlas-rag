"""
============================================================
test_parsers.py — 上传文件解析回归
============================================================
锁定 parse_document 的格式分发：txt（UTF-8/GBK）、md、docx（python-docx
现场生成内存文件）、pdf（手写最小 PDF fixture）、doc 拒绝并提示另存为
.docx、扫描件提示不支持 OCR。全部不落盘、无网络。
"""

import pytest

from app.parsers import ParseError, parse_document


def _build_pdf_stream(stream: str) -> bytes:
    """手写最小 PDF：单页 + 指定内容流（fixture 生成器，xref 偏移手工计算）。"""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream".encode("latin-1"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode("latin-1") + body + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode("latin-1")
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode("latin-1")
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n"
    ).encode("latin-1")
    return bytes(out)


def _build_pdf(text: str) -> bytes:
    return _build_pdf_stream(f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET")


def _build_docx(*paragraphs: str) -> bytes:
    """python-docx 现场生成内存 docx（它是运行时依赖，测试直接用）。"""
    import io

    import docx

    document = docx.Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_txt文件utf8解码():
    text = parse_document("笔记.txt", "第一段中文内容。\n\n第二段。".encode("utf-8"))
    assert text == "第一段中文内容。\n\n第二段。"


def test_txt文件gbk回退():
    # Windows 记事本默认 GBK：UTF-8 解码失败必须退化 GBK 而不是报错
    text = parse_document("笔记.txt", "中文内容，GBK 编码。".encode("gbk"))
    assert "中文内容" in text


def test_txt双重编码都失败报中文错误():
    with pytest.raises(ParseError, match="编码"):
        parse_document("笔记.txt", b"\xff\xfe\x81\x40")


def test_md文件按纯文本处理():
    text = parse_document("README.md", "# 标题\n\n正文".encode("utf-8"))
    assert text.startswith("# 标题")


def test_docx解析出段落():
    data = _build_docx("第一段内容", "", "第二段内容")
    text = parse_document("文档.docx", data)
    assert text == "第一段内容\n\n第二段内容"


def test_pdf文本层抽取():
    text = parse_document("paper.pdf", _build_pdf("Hello PDF World"))
    assert "Hello PDF World" in text


def test_扫描件pdf报中文错误且提示OCR不支持():
    # 纯图形内容流、没有任何文本对象：模拟扫描件
    scanned = _build_pdf_stream("1 0 0 RG 72 720 m 500 720 l S")
    with pytest.raises(ParseError, match="OCR"):
        parse_document("scan.pdf", scanned)


def test_doc拒绝并提示另存为docx():
    with pytest.raises(ParseError, match="另存为"):
        parse_document("老文档.doc", b"\xd0\xcf\x11\xe0")  # OLE 魔数：老 Word 文件头


def test_未知扩展名与无扩展名拒绝():
    with pytest.raises(ParseError, match="不支持"):
        parse_document("表格.xlsx", b"data")
    with pytest.raises(ParseError, match="扩展名"):
        parse_document("无扩展名", b"data")


def test_空文件与空内容拒绝():
    with pytest.raises(ParseError, match="空"):
        parse_document("空.txt", b"")
    with pytest.raises(ParseError, match="没有文本"):
        parse_document("空.md", b"  \n\n  ")
