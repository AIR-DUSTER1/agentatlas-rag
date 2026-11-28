"""
============================================================
chunking.py — 中文感知切块
============================================================
策略（按优先级）：
  1. Markdown 标题切分：# ~ ###### 每节独立，标题文本作为该节每块的前缀，
     让检索命中的片段自带上下文；
  2. 段落聚合：空行分段，段落顺序聚合到接近 chunk_size 为一块
     （段落边界本身是语义边界，不做段落间重叠）；
  3. 硬切兜底：单段超过 chunk_size 时先按句子边界（。！？；!?; 和换行）聚切，
     仍放不下的用固定窗口滑动切，相邻窗口保留 chunk_overlap 字符重叠，
     避免关键词正好落在边界两侧被切散。

纯函数、无 IO：main.py 传入 Settings 的 chunk_size / chunk_overlap。
"""

import re

# 标题行：1-6 个 # 加空格加非空文字
_HEADING_RE = re.compile(r"^#{1,6}\s+\S")
# 句子边界：中英文常见句末标点或换行之后（lookbehind，标点保留在前句）
_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[。！？；!?;\n])")

# 硬切时单块保底预算：标题前缀可能很长，不能把正文预算挤成 0
_MIN_BUDGET = 50


def _split_by_heading(text: str) -> list[tuple[str | None, str]]:
    """按 Markdown 标题分节；返回 [(标题行或 None, 该节正文)]，正文为空的节丢弃。"""
    sections: list[tuple[str | None, str]] = []
    current_heading: str | None = None
    current_lines: list[str] = []

    def flush() -> None:
        body = "\n".join(current_lines).strip()
        if body:
            sections.append((current_heading, body))
        current_lines.clear()

    for line in text.split("\n"):
        if _HEADING_RE.match(line):
            flush()
            current_heading = line.strip()
        else:
            current_lines.append(line)
    flush()
    return sections


def _hard_split(text: str, size: int, overlap: int) -> list[str]:
    """超长段落硬切：先按句子边界聚合，无边界可用时退化为固定窗口滑切。"""
    sentences = [s for s in _SENTENCE_BOUNDARY_RE.split(text) if s]
    chunks: list[str] = []
    buffer = ""
    for sentence in sentences:
        if len(sentence) > size:
            # 单句仍超长（无边界的长串）：固定窗口滑切，带 overlap
            if buffer:
                chunks.append(buffer)
                buffer = ""
            step = max(1, size - max(0, overlap))
            for start in range(0, len(sentence), step):
                chunks.append(sentence[start : start + size])
                if start + size >= len(sentence):
                    break
            continue
        if buffer and len(buffer) + len(sentence) > size:
            chunks.append(buffer)
            buffer = sentence
        else:
            buffer += sentence
    if buffer:
        chunks.append(buffer)
    return chunks


def _chunk_paragraphs(body: str, size: int, overlap: int) -> list[str]:
    """段内聚合：段落顺序累加到接近 size 为止；超长单段走硬切。"""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    chunks: list[str] = []
    buffer = ""
    for paragraph in paragraphs:
        if len(paragraph) > size:
            if buffer:
                chunks.append(buffer)
                buffer = ""
            chunks.extend(_hard_split(paragraph, size, overlap))
            continue
        if buffer and len(buffer) + 1 + len(paragraph) > size:
            chunks.append(buffer)
            buffer = paragraph
        else:
            buffer = f"{buffer}\n{paragraph}" if buffer else paragraph
    if buffer:
        chunks.append(buffer)
    return chunks


def chunk_text(text: str, size: int = 500, overlap: int = 80) -> list[str]:
    """把一段文档文本切成带上下文前缀的块列表；空文本返回空列表。"""
    if size <= 0:
        raise ValueError(f"chunk_size 必须为正数，收到 {size}")
    normalized = text.replace("\r\n", "\n").strip()
    if not normalized:
        return []

    chunks: list[str] = []
    for heading, body in _split_by_heading(normalized):
        prefix = f"{heading}\n" if heading else ""
        budget = max(_MIN_BUDGET, size - len(prefix))
        for piece in _chunk_paragraphs(body, budget, overlap):
            chunks.append(prefix + piece)
    return chunks
