# pdf-document-reader 适配说明

- 上游参考：anthropics/skills/pdf (`e4bb5d960d87126ff3b3a8af1a104b7db67560ba`, Apache-2.0)。
- 项目化改造：复用 BoxPilot 导入期 `pypdf` 生成的 `text/*.pages.jsonl` 按页映射，禁止运行时联网或安装外部 OCR 依赖；增加扫描件显式无文本声明红线。
