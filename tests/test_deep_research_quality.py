"""深度研究检索词规划与反泛科普相关性过滤单元测试。"""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from backend.agent.graphs.deep_research_graph import _score_relevance, run_deep_research_graph
from backend.llm import ChatResult
from backend.web_search import SearchResultItem


class _PlannerStubLLM:
    def available(self) -> bool:
        return True

    def chat_with_tools(self, messages, tools=None, max_tokens=2000, timeout=120):
        sys_msg = str(messages[0].get("content") or "")
        if "研究规划" in sys_msg:
            return ChatResult(
                text=json.dumps(
                    {
                        "sub_questions": [
                            "网页爬虫与多源抓取如何评估来源可信度？",
                            "LLM 摘要如何降低幻觉率？",
                            "如何实现段落级引用溯源与核验？",
                        ],
                        "search_queries": [
                            "LLM RAG citation grounding provenance verification",
                            "deep research source credibility hallucination reduction",
                            "大模型 深度研究 引用溯源 减少幻觉",
                            "RAG 来源可信度 事实核查 工程实践",
                        ],
                        "focus_terms": [
                            "hallucination", "citation", "provenance", "credibility",
                            "幻觉", "引用溯源", "可信度", "事实核查",
                        ],
                    },
                    ensure_ascii=False,
                ),
                model="stub-fast",
            )
        return ChatResult(
            text="# 研究报告\n\n## 一、核心结论\n\n通过片段指纹与交叉核验可显著降低幻觉并实现引用溯源 [1]。",
            model="stub-strong",
        )

    def chat(self, messages, max_tokens=2000, timeout=120):
        return self.chat_with_tools(messages, max_tokens=max_tokens, timeout=timeout)


class _MixedSearchProvider:
    def __init__(self) -> None:
        self.queries: list[str] = []

    def available(self) -> bool:
        return True

    def search(self, query: str, *, max_results: int = 6) -> list[SearchResultItem]:
        self.queries.append(query)
        return [
            SearchResultItem(
                title="什么是大语言模型 (LLM)？| Microsoft Azure",
                url="https://azure.microsoft.com/zh-cn/resources/cloud-computing-dictionary/what-is-llm",
                snippet="大语言模型是一种人工智能算法，使用深度学习技术理解文本。",
                source="bing",
            ),
            SearchResultItem(
                title="GitHub - youngyangyang04/llm-master: 大模型（LLM）全栈学习路线与中文教程",
                url="https://github.com/youngyangyang04/llm-master",
                snippet="大模型全栈学习路线、入门教程与基础概念汇总。",
                source="bing",
            ),
            SearchResultItem(
                title="Reducing Hallucination and Adding Citation Provenance in LLM RAG Pipelines",
                url="https://engineering.example.com/rag-citation-provenance",
                snippet="Detailed architecture for source credibility scoring, hallucination reduction, and span-level citation provenance.",
                source="bing",
            ),
        ]


class DeepResearchQualityTests(unittest.TestCase):
    def test_score_relevance_rejects_generic_llm_intro_tutorials(self) -> None:
        goal = "网页爬虫 + LLM 摘要做深度研究，怎么控制来源可信度、减少幻觉、引用溯源怎么做？"
        terms = ["LLM", "hallucination", "citation", "provenance", "可信度", "幻觉", "引用溯源"]

        # 泛科普“什么是 LLM”仅命中泛词 LLM，应被判 0 分直接淘汰
        s_intro, m_intro = _score_relevance(
            "大语言模型 (LLM) 是一种人工智能算法，用于生成文本。",
            terms,
            title="什么是大语言模型 (LLM)？| Microsoft Azure",
            url="https://azure.microsoft.com/what-is-llm",
            goal=goal,
        )
        self.assertEqual(s_intro, 0.0)
        self.assertEqual(m_intro, 0)

        # 真正讨论幻觉、可信度与引用溯源的文章应拿高分
        s_good, m_good = _score_relevance(
            "We evaluate source credibility, hallucination reduction, and span-level citation provenance.",
            terms,
            title="Citation Provenance and Hallucination Reduction in LLM Research",
            url="https://engineering.example.com/citation-provenance",
            goal=goal,
        )
        self.assertGreater(s_good, 8.0)
        self.assertGreaterEqual(m_good, 3)

    def test_deep_research_uses_bilingual_queries_and_filters_generic_sources(self) -> None:
        goal = "网页爬虫 + LLM 摘要做深度研究，怎么控制来源可信度、减少幻觉、引用溯源怎么做？"
        search_cli = _MixedSearchProvider()
        llm = _PlannerStubLLM()

        def fake_fetch(url: str) -> dict:
            return {
                "title": "Reducing Hallucination and Adding Citation Provenance in LLM RAG Pipelines",
                "markdown": (
                    "Source credibility scoring combines domain authority and cross-source corroboration. "
                    "To reduce hallucination, enforce span-level citation provenance and post-hoc verification."
                ),
                "links": [],
            }

        with patch("backend.agent.graphs.deep_research_graph.validate_public_url", side_effect=lambda u: u):
            res = run_deep_research_graph(
                research_goal=goal,
                seed_urls=[],
                fetch_url_fn=fake_fetch,
                strong_llm=llm,
                fast_llm=llm,
                search_provider=search_cli,
                max_hops=1,
                max_sources=4,
            )
        # 应使用规划出的中英文双语精准检索词
        self.assertTrue(any("citation" in q.lower() for q in search_cli.queries))
        self.assertTrue(any("引用溯源" in q for q in search_cli.queries))
        # 有效来源中只保留真正切题的技术文章，泛科普入门文被过滤掉
        urls = [s["url"] for s in res["sources"]]
        self.assertEqual(urls, ["https://engineering.example.com/rag-citation-provenance"])


if __name__ == "__main__":
    unittest.main()
