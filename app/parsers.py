"""
============================================================
parsers.py — 上传文件解析（字节 → 纯文本）
============================================================
Web 管理界面的服务端统一解析入口：UI 把文件原样 POST 上来，
本模块按扩展名分发解析，产出与 /ingest 相同形态的纯文本，
后续切块策略对四种格式完全一致。

支持范围（与 AGENTS.md §1 边界一致，不做 OCR）：
  .txt / .md / .markdown / .log  UTF-8 优先，失败退化 GBK
  .pdf                           pypdf 逐页抽取文本层；无文本层（扫描件）报错
  .docx                          python-docx 按段落抽取
  .doc                           老 Word 二进制格式无可靠纯 Python 解析，
                                 明确拒绝并提示另存为 .docx

只管解析，不知道 Milvus / embedding 存在；超长限制由 main.py 限额统一管。
"""

import re
from io import BytesIO

# PDF / DOCX 解析是懒加载的重依赖，导入失败只影响对应格式（测试与纯契约环境可跳过）
try:
    from pypdf import PdfReader
except ImportError:  # pragma: no cover - 仅在未安装 pypdf 的最小环境触发
    PdfReader = None  # type: ignore[assignment]

try:
    import docx as _docx
except ImportError:  # pragma: no cover - 仅在未安装 python-docx 的最小环境触发
    _docx = None  # type: ignore[assignment]

# 纯文本类扩展名：UTF-8 解码失败退化 GBK（中文 Windows 记事本默认编码）
_TEXT_SUFFIXES = (".txt", ".md", ".markdown", ".log")

# 扩展名归一：去掉路径与大小写差异，统一小写带点
_SUFFIX_RE = re.compile(r"\.(?P<suffix>[A-Za-z0-9]+)$")

# 依赖缺失 / 格式不支持时统一从这里取中文文案
_DEP_HINT = "服务未安装解析依赖，请在部署环境执行 pip install -r requirements.txt"


class ParseError(ValueError):
    """文件解析失败；消息面向 UI 用户，一律中文并说明该怎么改。"""


def _suffix_of(filename: str) -> str:
    match = _SUFFIX_RE.search(filename.strip())
    return f".{match.group('suffix').lower()}" if match else ""


def _decode_text(data: bytes) -> str:
    """UTF-8 优先解码，失败退化 GBK；两者都失败说明不是文本文件。"""
    for encoding in ("utf-8", "gbk"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ParseError(
        "文件既不是 UTF-8 也不是 GBK 编码的纯文本，请确认上传的是文本类文件（.txt / .md）"
    )


def _parse_pdf(data: bytes) -> str:
    if PdfReader is None:
        raise ParseError(_DEP_HINT)
    try:
        reader = PdfReader(BytesIO(data))
        pages = [(page.extract_text() or "") for page in reader.pages]
    except Exception as exc:  # pypdf 对损坏文件抛的是各类底层异常，统一转领域错误
        raise ParseError(f"PDF 解析失败，文件可能已损坏：{exc}") from exc
    text = "\n".join(pages).strip()
    if not text:
        raise ParseError(
            "PDF 没有可抽取的文本层（疑似扫描件）。本服务暂不支持 OCR，"
            "请先用文字识别工具转换后再上传"
        )
    return text


def _parse_docx(data: bytes) -> str:
    if _docx is None:
        raise ParseError(_DEP_HINT)
    try:
        document = _docx.Document(BytesIO(data))
        paragraphs = [p.text.strip() for p in document.paragraphs if p.text.strip()]
    except Exception as exc:  # python-docx 对损坏文件抛结构性异常，统一转领域错误
        raise ParseError(f"DOCX 解析失败，文件可能已损坏：{exc}") from exc
    if not paragraphs:
        raise ParseError("DOCX 里没有可抽取的文本内容")
    return "\n\n".join(paragraphs)


def parse_document(filename: str, data: bytes) -> str:
    """按扩展名把上传文件解析为纯文本；不支持的格式抛中文 ParseError。

    空文件与解析后无文本都视为失败——调用方（main.py）不用重复判空。
    """
    if not data:
        raise ParseError("上传的文件是空的，请检查后重新上传")
    suffix = _suffix_of(filename)
    if not suffix:
        raise ParseError(
            f"无法从文件名 {filename!r} 识别扩展名，支持：.txt / .md / .pdf / .docx"
        )
    if suffix in _TEXT_SUFFIXES:
        text = _decode_text(data).replace("\r\n", "\n").strip()
        if not text:
            raise ParseError("文件解析后没有文本内容")
        return text
    if suffix == ".pdf":
        return _parse_pdf(data)
    if suffix == ".docx":
        return _parse_docx(data)
    if suffix == ".doc":
        raise ParseError("暂不支持老式 .doc（Word 97-2003）格式，请另存为 .docx 后上传")
    raise ParseError(
        f"不支持的文件格式 {suffix}，当前支持：.txt / .md / .pdf / .docx"
        "（.doc 请另存为 .docx）"
    )
