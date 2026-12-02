"""文件职责：校验 Agent 发布的声明式图表，禁止可执行代码和外部资源。"""

from __future__ import annotations

import json
import math
from typing import Any

TOP_KEYS = {'title', 'legend', 'tooltip', 'grid', 'xAxis', 'yAxis', 'series', 'dataset', 'color', 'backgroundColor', 'textStyle', 'animation', 'dataZoom', 'visualMap'}
UNSAFE_KEYS = {'__proto__', 'prototype', 'constructor', 'formatter', 'renderItem', 'onclick', 'link', 'sublink', 'image', 'symbol', 'rich', 'graphic', 'toolbox'}
TYPES = {'line', 'bar', 'pie', 'scatter', 'heatmap', 'radar'}


def validate_chart(payload: bytes) -> dict[str, Any]:
    if len(payload) > 1_000_000:
        raise ValueError('图表配置过大')
    option = json.loads(payload)
    if not isinstance(option, dict) or not set(option).issubset(TOP_KEYS):
        raise ValueError('不支持的图表配置')
    count = 0

    def walk(value: Any, depth: int) -> None:
        nonlocal count
        count += 1
        if depth > 15 or count > 50_000:
            raise ValueError('图表配置过于复杂')
        if isinstance(value, str) and (len(value) > 10_000 or any(t in value.lower() for t in ('<', 'javascript:', 'data:', 'image://'))):
            raise ValueError('图表含不安全文本')
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError('图表数值必须有限')
        if isinstance(value, dict):
            for key, child in value.items():
                if key in UNSAFE_KEYS or key.lower().startswith('on'):
                    raise ValueError('不支持的图表选项：' + key)
                walk(child, depth + 1)
        elif isinstance(value, list):
            for child in value:
                walk(child, depth + 1)

    walk(option, 0)
    series = option.get('series')
    if not isinstance(series, list) or len(series) > 20 or not all(isinstance(s, dict) and s.get('type') in TYPES for s in series):
        raise ValueError('不支持的图表类型')
    return option
