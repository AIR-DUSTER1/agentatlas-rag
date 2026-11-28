"""
============================================================
test_chunking.py — 中文感知切块回归
============================================================
锁四条：标题前缀保留上下文、段落聚合不超预算、超长硬切带重叠且不丢内容、
CRLF 归一与空文本短路。
"""

import pytest

from app.chunking import chunk_text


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
