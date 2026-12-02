# -*- coding: utf-8 -*-
"""Charles / 技能脚本的模型名：以 settings.yaml 为准，环境变量可覆盖。"""
from __future__ import annotations

import os

from src.config import load_settings


def deepseek_chat_model() -> str:
    name = os.environ.get("LLM_MODEL", "").strip()
    if name:
        return name
    settings = load_settings()
    return settings["llm"]["providers"]["deepseek"]["model"]


def dashscope_chat_model() -> str:
    name = os.environ.get("DASHSCOPE_CHAT_MODEL", "").strip()
    if name:
        return name
    settings = load_settings()
    cfg = settings["llm"]["providers"]["dashscope"]
    return (cfg.get("model") or "").strip() or "qwen-plus"


def dashscope_embedding_model() -> str:
    """须与已建 FAISS 索引的 embedding 一致（见 index_meta.json）。"""
    name = os.environ.get("DASHSCOPE_EMBEDDING_MODEL", "").strip()
    if name:
        return name
    settings = load_settings()
    charles = settings.get("charles") or {}
    return charles.get("dashscope_embedding_model") or "text-embedding-v4"
