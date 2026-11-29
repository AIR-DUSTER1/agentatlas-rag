"""
============================================================
test_chunking.py — 中文感知切块回归
============================================================
锁两条管线：chunk_text 契约默认管线（标题前缀 / 段落聚合 / 硬切重叠 /
CRLF 归一）与 chunk_text_by_strategy 三策略（fixed / paragraph /
paragraph_context）。全部断言中文错误可读。
"""

import pytest

from app.chunking import (
    STRATEGY_FIXED,
    STRATEGY_PARAGRAPH,
    STRATEGY_PARAGRAPH_CONTEXT,
    chunk_text,
    chunk_text_by_strategy,
)


def test_空文本与纯空白返回空列表():
    assert chunk_text("") == []
    assert chunk_text("   \n  \t ") == []


def test_标题作为每块前缀保留检索上下文():
    text = "# 使用指南\n\n第一段讲安装。\n\n## 高级用法\n\n第二段讲配置。"
    chunks = chunk_text(text, size=500, overlap=20)
    assert len(chunks) == 2
    assert chunks[0].startswith("# 使用指南")
    assert "第一段讲安装" in chunks[0]
    assert chunks[1].startswith("## 高级用法")
    assert "第二段讲配置" in chunks[1]


def test_小段落聚合进同一块():
    text = "\n\n".join(f"段落{i}内容简短。" for i in range(10))
    chunks = chunk_text(text, size=500, overlap=20)
    assert len(chunks) == 1
    assert "段落0" in chunks[0] and "段落9" in chunks[0]


def test_超长段落硬切不丢内容且不超过预算():
    text = "甲" * 1000  # 无句读边界：强制走固定窗口滑切
    chunks = chunk_text(text, size=200, overlap=20)
    assert len(chunks) >= 2
    assert all(len(c) <= 200 for c in chunks)
    assert chunks[0] == "甲" * 200
    # overlap 保证窗口衔接处不丢字：总字符数（含重叠）≥ 原文长度
    assert sum(len(c) for c in chunks) >= 1000


def test_句子边界优先于固定窗口():
    text = "。".join(f"第{i}句" for i in range(30)) + "。"
    chunks = chunk_text(text, size=60, overlap=10)
    assert len(chunks) >= 2
    assert all(len(c) <= 60 for c in chunks)
    assert all(c.startswith("第") for c in chunks), "句子聚合不应把句子切成两半"


def test_CRLF归一():
    chunks = chunk_text("# 标题\r\n\r\n正文第一段。\r\n\r\n正文第二段。", size=500, overlap=20)
    assert len(chunks) == 1
    assert "\r" not in chunks[0]


def test_非法chunk_size拒绝():
    with pytest.raises(ValueError):
        chunk_text("内容", size=0)


# ---------------------------------------------------------------------------
# chunk_text_by_strategy 三策略（Web 管理界面可选）
# ---------------------------------------------------------------------------
def test_fixed策略纯窗口滑切带重叠():
    text = "甲" * 1000  # 无句读无段落：机械窗口
    chunks = chunk_text_by_strategy(text, STRATEGY_FIXED, size=200, overlap=20)
    assert chunks[0] == "甲" * 200
    assert len(chunks) >= 5
    assert all(len(c) <= 200 for c in chunks)
    # step = size - overlap：窗口衔接处不丢字
    assert sum(len(c) for c in chunks) >= 1000


def test_fixed策略与默认管线不同_不感知标题():
    text = "# 标题\n\n正文一段。"
    chunks = chunk_text_by_strategy(text, STRATEGY_FIXED, size=50, overlap=0)
    # 标题行只是普通文本参与窗口，不会成为独立前缀
    assert any("标题" in c and "正文" in c for c in chunks)


def test_paragraph策略一段一块():
    text = "第一段内容。\n\n第二段内容。\n\n第三段内容。"
    chunks = chunk_text_by_strategy(text, STRATEGY_PARAGRAPH, size=500, overlap=0)
    assert chunks == ["第一段内容。", "第二段内容。", "第三段内容。"]


def test_paragraph策略超长段落硬切兜底():
    text = "短段。\n\n" + "乙" * 500  # 第二段远超 size：句子聚合+滑切兜底
    chunks = chunk_text_by_strategy(text, STRATEGY_PARAGRAPH, size=100, overlap=10)
    assert chunks[0] == "短段。"
    assert len(chunks) >= 2
    assert all(len(c) <= 100 for c in chunks[1:])
    assert sum(len(c) for c in chunks[1:]) >= 500


def test_paragraph_context策略前后带邻段一部分():
    text = "\n\n".join(f"第{i}段" + "字" * 20 for i in range(3))
    chunks = chunk_text_by_strategy(text, STRATEGY_PARAGRAPH_CONTEXT, size=500, overlap=0, context_chars=10)
    assert len(chunks) == 3
    # 首块只有下一段头部；中块前后都有；尾块只有上一段尾部
    assert chunks[0].startswith("第0段") and chunks[0].endswith("第1段" + "字" * 7)
    assert chunks[1].startswith("字" * 10) and chunks[1].endswith("第2段" + "字" * 7)
    assert chunks[2].startswith("字" * 10) and chunks[2].endswith("第2段" + "字" * 20)
    # 本段正文必须完整保留
    assert "第1段" + "字" * 20 in chunks[1]


def test_paragraph_context策略超长段只有首尾片挂邻段上下文():
    long_para = "丙" * 300  # size=100 时会被硬切成 3 片
    text = "前段。\n\n" + long_para + "\n\n" + "后段。"
    chunks = chunk_text_by_strategy(text, STRATEGY_PARAGRAPH_CONTEXT, size=100, overlap=0, context_chars=5)
    assert len(chunks) == 5
    # 短段"前段。/后段。"也带上下文：分别挂长段头部/尾部的前 5 字符
    assert chunks[0] == "前段。\n" + "丙" * 5
    assert chunks[4] == "丙" * 5 + "\n后段。"
    # 长段 3 片：首片带"前段。"，中间片纯净，尾片带"后段。"
    assert chunks[1] == "前段。\n" + "丙" * 100
    assert chunks[2] == "丙" * 100, "中间片不重复挂邻段内容"
    assert chunks[3] == "丙" * 100 + "\n后段。"


def test_paragraph_context为零时等价段落策略():
    text = "第一段。\n\n第二段。"
    assert chunk_text_by_strategy(text, STRATEGY_PARAGRAPH_CONTEXT, size=500, overlap=0, context_chars=0) == \
           chunk_text_by_strategy(text, STRATEGY_PARAGRAPH, size=500, overlap=0)


def test_策略参数非法时报中文错误():
    with pytest.raises(ValueError, match="未知切块策略"):
        chunk_text_by_strategy("内容", "magic")
    with pytest.raises(ValueError, match="chunk_size"):
        chunk_text_by_strategy("内容", STRATEGY_FIXED, size=0)
    with pytest.raises(ValueError, match="overlap"):
        chunk_text_by_strategy("内容", STRATEGY_FIXED, overlap=-1)
    with pytest.raises(ValueError, match="context_chars"):
        chunk_text_by_strategy("内容", STRATEGY_PARAGRAPH_CONTEXT, context_chars=-1)


def test_策略管线空文本与CRLF归一():
    assert chunk_text_by_strategy("", STRATEGY_FIXED) == []
    chunks = chunk_text_by_strategy("第一段。\r\n\r\n第二段。", STRATEGY_PARAGRAPH, size=500, overlap=0)
    assert chunks == ["第一段。", "第二段。"]
