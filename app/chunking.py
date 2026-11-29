"""
============================================================
chunking.py — 中文感知切块
============================================================
两条入口：

1. chunk_text（契约默认管线，agentatlas /ingest 使用），按优先级：
   a. Markdown 标题切分：# ~ ###### 每节独立，标题文本作为该节每块的前缀，
      让检索命中的片段自带上下文；
   b. 段落聚合：空行分段，段落顺序聚合到接近 chunk_size 为一块
      （段落边界本身是语义边界，不做段落间重叠）；
   c. 硬切兜底：单段超过 chunk_size 时先按句子边界（。！？；!?; 和换行）聚切，
      仍放不下的用固定窗口滑动切，相邻窗口保留 chunk_overlap 字符重叠，
      避免关键词正好落在边界两侧被切散。

2. chunk_text_by_strategy（Web 管理界面可选策略，机械规则、无标题逻辑）：
   - fixed：固定长度窗口滑切，相邻窗口保留 overlap 字符重叠；
   - paragraph：空行分段，一段一块；超长单段按句子聚合+滑切兜底；
   - paragraph_context：一段一块的基础上，每块前带上一段尾部、后带下一段
     头部各 context_chars 字符——检索命中时能"看到"邻段内容；
     单段被硬切成多片时，上一段尾部只加首片、下一段头部只加尾片。

纯函数、无 IO：main.py 传入 Settings 或请求参数。
"""

import re

# 标题行：1-6 个 # 加空格加非空文字
_HEADING_RE = re.compile(r"^#{1,6}\s+\S")
# 句子边界：中英文常见句末标点或换行之后（lookbehind，标点保留在前句）
_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[。！？；!?;\n])")
# 段落边界：空行分隔（首尾空白段落丢弃）
_PARAGRAPH_SPLIT_RE = re.compile(r"\n\s*\n")

# 硬切时单块保底预算：标题前缀可能很长，不能把正文预算挤成 0
_MIN_BUDGET = 50

# ---- Web 管理界面可选的切块策略（值与 UI 下拉框、测试断言保持一致） ----
STRATEGY_FIXED = "fixed"
STRATEGY_PARAGRAPH = "paragraph"
STRATEGY_PARAGRAPH_CONTEXT = "paragraph_context"
STRATEGIES = (STRATEGY_FIXED, STRATEGY_PARAGRAPH, STRATEGY_PARAGRAPH_CONTEXT)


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


def _split_paragraphs(body: str) -> list[str]:
    """空行分段，去掉首尾空白段落。"""
    return [p.strip() for p in _PARAGRAPH_SPLIT_RE.split(body) if p.strip()]


def _chunk_paragraphs(body: str, size: int, overlap: int) -> list[str]:
    """段内聚合：段落顺序累加到接近 size 为止；超长单段走硬切。"""
    paragraphs = _split_paragraphs(body)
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


def _fixed_windows(text: str, size: int, overlap: int) -> list[str]:
    """固定长度窗口滑切：不感知句子和段落，step = size - overlap。"""
    step = max(1, size - max(0, overlap))
    chunks: list[str] = []
    start = 0
    while start < len(text):
        chunks.append(text[start : start + size])
        if start + size >= len(text):
            break
        start += step
    return chunks


def _context_chunks(paragraphs: list[str], size: int, overlap: int, context_chars: int) -> list[str]:
    """段落上下文块：每段先切块（超长硬切），首片带上段尾部、尾片带下段头部。

    上下文只挂在与邻段相邻的片上：中间片不重复挂邻段内容，避免无谓放大重叠。
    """
    per_para: list[list[str]] = [
        _hard_split(para, size, overlap) if len(para) > size else [para] for para in paragraphs
    ]
    chunks: list[str] = []
    for i, pieces in enumerate(per_para):
        prev_tail = per_para[i - 1][-1][-context_chars:] if context_chars and i > 0 else ""
        next_head = per_para[i + 1][0][:context_chars] if context_chars and i + 1 < len(per_para) else ""
        for j, piece in enumerate(pieces):
            parts: list[str] = []
            if prev_tail and j == 0:
                parts.append(prev_tail)
            parts.append(piece)
            if next_head and j == len(pieces) - 1:
                parts.append(next_head)
            chunks.append("\n".join(parts))
    return chunks


def chunk_text_by_strategy(
    text: str,
    strategy: str = STRATEGY_FIXED,
    size: int = 500,
    overlap: int = 80,
    context_chars: int = 100,
) -> list[str]:
    """按 UI 请求指定的策略切块；参数不合法抛中文 ValueError。

    与 chunk_text（契约默认管线）的区别：机械规则、不感知 Markdown 标题，
    便于用户精确控制每块长度与段落边界。
    """
    if strategy not in STRATEGIES:
        raise ValueError(f"未知切块策略 {strategy!r}，可选值：{' / '.join(STRATEGIES)}")
    if size <= 0:
        raise ValueError(f"chunk_size 必须为正数，收到 {size}")
    if overlap < 0:
        raise ValueError(f"chunk_overlap 不能为负数，收到 {overlap}")
    if context_chars < 0:
        raise ValueError(f"context_chars 不能为负数，收到 {context_chars}")
    normalized = text.replace("\r\n", "\n").strip()
    if not normalized:
        return []

    if strategy == STRATEGY_FIXED:
        return _fixed_windows(normalized, size, overlap)
    paragraphs = _split_paragraphs(normalized)
    if strategy == STRATEGY_PARAGRAPH:
        chunks: list[str] = []
        for para in paragraphs:
            chunks.extend(_hard_split(para, size, overlap) if len(para) > size else [para])
        return chunks
    return _context_chunks(paragraphs, size, overlap, context_chars)
