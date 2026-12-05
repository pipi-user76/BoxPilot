# BoxPilot 知识库三路检索效果评测报告

- 样本规模：15 篇文档 / 60 条「问题 - 必命中文档」评测集
- 嵌入引擎：LocalHashEmbedder (384d 离线确定性特征哈希)
- 评测路径：`FTS5`（SQLite 全文词法）、`Vector`（余弦向量检索）、`RRF`（Reciprocal Rank Fusion 混合检索）

## 总体指标对比

| 检索模式 | Hit@1 | Hit@3 | Hit@5 | MRR@5 | 未命中数 | 平均延迟 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `FTS5` | 88.3% | 93.3% | 95.0% | 0.910 | 3 | 4.84 |
| `VECTOR` | 76.7% | 86.7% | 90.0% | 0.819 | 6 | 2.85 |
| `RRF` | 90.0% | 98.3% | 100.0% | 0.938 | 0 | 5.55 |

## RRF 分场景命中率

| 场景类别 | 样本数 | Hit@3 | Hit@5 |
| --- | ---: | ---: | ---: |
| `chinese_qa` | 14 | 92.9% | 100.0% |
| `exact_term` | 22 | 100.0% | 100.0% |
| `semantic_paraphrase` | 13 | 100.0% | 100.0% |
| `troubleshooting` | 11 | 100.0% | 100.0% |

## 复现命令

```powershell
# 离线确定性复现（CI / 无外网环境）
uv run python scripts/eval_kb_retrieval.py --output docs/kb_retrieval_eval.md

# 使用当前 .env 配置的真实 Embedding API 复现
uv run python scripts/eval_kb_retrieval.py --live-llm --output docs/kb_retrieval_eval.md
```
