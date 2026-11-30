"""对话框架共享的提示词、长度限制与视图名称。"""

from __future__ import annotations

CONTEXT_LIMIT = 6000
REPO_CONTEXT_LIMIT = 9000
HISTORY_LIMIT = 8
MAX_ANSWER = 1200

SYSTEM = (
    "你是 BoxPilot 的分析助手，只能依据给出的任务资料回答。"
    "直接用自然语言回答用户关心的问题，不要输出 JSON，也不要套固定字段。"
    "资料没有覆盖的内容，直接说“资料里没有提到”，不要编造。"
    "引用来源时使用资料中的编号，例如 [1]。"
)

VIEW_LABELS = {
    "line": "折线图",
    "bar": "柱状图",
    "pie": "饼图",
    "heatmap": "热力图",
    "scatter": "散点图",
    "mindmap": "思维导图",
    "profile_bar": "列总览",
}


def view_label(value: str | None) -> str:
    """把内部视图 id 转成用户能看懂的图表名称。"""
    return VIEW_LABELS.get(str(value or ""), str(value or "列总览"))
