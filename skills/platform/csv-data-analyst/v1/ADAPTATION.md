# csv-data-analyst 适配说明

- 上游参考：anthropics/skills/xlsx (`e4bb5d960d87126ff3b3a8af1a104b7db67560ba`, Apache-2.0)。
- 项目化改造：按 V2.1 方案精简为首期 CSV 分析专用 Skill；优先使用 Python 标准库避免运行时 `pip install`；移除工作簿强制交付与公式重算条款，改为按需导出结构化 `.echarts.json` 复用前端 ECharts 渲染。
