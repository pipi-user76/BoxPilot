# web-deep-research v1 适配说明

- 来源：BoxPilot V3.1 自研（结合学长 DeepResearch 建议与有界安全采集约束）。
- 适配点：强绑定 `web_fetch_guarded`（`url_guard.py` SSRF 校验）、可插拔 `web_search_optional` 与 V2.1 软预算优雅收尾机制。
