"""文件职责：集中定义后端运行配置，并支持从 .env 覆盖默认值。

沙箱工作目录来自实际环境 /home/gem；产物目录使用项目根目录 artifacts。
"""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    PROJECT_NAME: str = "BoxPilot API"
    PROJECT_VERSION: str = "0.1.0"
    SANDBOX_URL: str = "http://127.0.0.1:8080"
    SANDBOX_WORK_ROOT: str = "/home/gem/boxpilot"
    SANDBOX_TIMEOUT_SECONDS: int = 120
    SANDBOX_HEALTH_TIMEOUT_SECONDS: int = 5
    DATABASE_PATH: Path = Path("data/boxpilot.db")
    CHROMA_PATH: Path = Path("data/chroma")
    KB_UPLOAD_MAX_BYTES: int = 10 * 1024 * 1024
    KB_AUTO_INGEST: bool = False
    KB_AUTO_INGEST_NAME: str = "任务归档"
    KB_REWRITE: bool = False
    KB_LLM_MODEL: str = "qwen-plus"
    KB_RERANK: bool = False
    ARTIFACT_ROOT: Path = Path("artifacts")
    MAX_ARTIFACT_BYTES: int = 20 * 1024 * 1024
    MAX_CSV_UPLOAD_BYTES: int = 5 * 1024 * 1024
    MAX_CSV_FILES: int = 5
    MAX_CSV_TOTAL_BYTES: int = 20 * 1024 * 1024
    TRUSTED_GIT_HOSTS: str = "github.com,gitee.com,gitlab.com"
    REPO_CLONE_ATTEMPTS: int = 2
    REPO_CLONE_TIMEOUT_SECONDS: int = 55
    REPO_GITHUB_MIRROR_PREFIX: str = ""
    REPO_TEST_TIMEOUT_SECONDS: int = 180
    REPO_INSTALL_TIMEOUT_SECONDS: int = 120
    REPO_PYTHON_INSTALL_TIMEOUT_SECONDS: int = 120
    # uv 的两类源要分开配置：UV_INDEX_URL 管 Python 包，UV_PYTHON_INSTALL_MIRROR 管解释器下载。
    # 默认走 npmmirror，GitHub 直连过慢时也能在几秒内装好 3.13；需要官方源时显式设为空字符串。
    # 默认阿里云为主源、清华源为备用源，避免沙箱直连 PyPI 超时；需要官方源时显式设为空字符串。
    UV_INDEX_URL: str = "https://mirrors.aliyun.com/pypi/simple/"
    UV_EXTRA_INDEX_URL: str = "https://pypi.tuna.tsinghua.edu.cn/simple"
    UV_PYTHON_INSTALL_MIRROR: str = (
        "https://registry.npmmirror.com/-/binary/python-build-standalone"
    )
    NPM_REGISTRY_URL: str = "https://registry.npmmirror.com"
    WEB_ACCEPTANCE_TIMEOUT_SECONDS: int = 60
    # 正文提取：优先用 trafilatura 解析原始 DOM，过短或失败时回退到沙箱 Readability/可见文本。
    EXTRACT_ENGINE: str = "trafilatura"
    EXTRACT_MIN_CHARS: int = 200
    EXTRACT_MAX_HTML: int = 2_000_000
    # 步骤级与任务级兜底超时：即使沙箱请求卡死，调度器也不会无限期停在 RUNNING。
    STEP_TIMEOUT_SECONDS: int = 240
    AUTO_RETRY_ATTEMPTS: int = 1
    TASK_TIMEOUT_SECONDS: int = 900
    ENABLE_DEMO_TASKS: bool = True
    LOG_LEVEL: str = "INFO"
    LOG_FILE: Path = Path("logs/boxpilot.jsonl")
    TASK_PAGE_SIZE_DEFAULT: int = 20
    TASK_PAGE_SIZE_MAX: int = 100
    PREVIEW_TEXT_LIMIT: int = 200_000
    # 安全边界：同一任务参数在窗口内只允许创建一次；限流按来源 IP 计数，0 表示关闭。
    DEDUPE_WINDOW_SECONDS: int = 300
    RATE_LIMIT_PER_MINUTE: int = 20
    URL_MAX_LENGTH: int = 2048
    COMMAND_MAX_LENGTH: int = 8192
    # 本机代理把域名解析到 198.18.0.0/15 时是否放行；云服务器建议设为 false。
    TRUST_PROXY_DNS: bool = True
    # 登录会话：生产环境必须显式设置 SESSION_SECRET，否则每次重启都会让所有会话失效。
    SESSION_SECRET: str = ""
    SESSION_MAX_AGE_SECONDS: int = 7 * 24 * 3600
    SESSION_COOKIE_SECURE: bool = False
    AUTH_REQUIRED: bool = True
    # LLM 网关：兼容 OpenAI 协议的任意服务；未配置 API Key 时调用方应自行降级。
    LLM_BASE_URL: str = "https://api.openai.com/v1"
    LLM_API_KEY: str = ""
    LLM_MODEL: str = "gpt-4o-mini"
    LLM_EMBEDDING_MODEL: str = "text-embedding-3-small"
    LLM_TIMEOUT_SECONDS: int = 240
    # 主模型不可用时尝试的备用对话模型（空字符串关闭）。
    LLM_FALLBACK_MODEL: str = "qwen-plus"
    LLM_MAX_RETRIES: int = 2
    LLM_TEMPERATURE: float | None = None
    LLM_MAX_OUTPUT_TOKENS: int = 2000
    # 默认遵循系统代理；若本机代理干扰国内模型域名（如 dashscope.aliyuncs.com），可在 .env 设为 false 走直连
    LLM_TRUST_ENV_PROXY: bool = True
    # 定时任务：后台线程按固定间隔扫描到期记录，不依赖外部 cron 服务。
    SCHEDULE_POLL_SECONDS: int = 20
    SCHEDULE_MAX_PER_TICK: int = 5
    # 执行架构模式：inline（单进程内联，默认兼容开发与单测）| queue（API 写 SQLite WAL 队列，独立 Worker 消费并支持断点恢复）
    EXECUTION_MODE: str = "inline"
    WORKER_POLL_SECONDS: float = 0.5
    WORKER_HEARTBEAT_SECONDS: float = 5.0
    WORKER_STALE_SECONDS: int = 90
    # 云端 Agent 工作空间与 Skill 执行配置（V2.1）
    WORKSPACE_ROOT: Path = Path("data/workspaces")
    SKILL_ROOT: Path = Path("skills/platform")
    WORKSPACE_AGENT_ENABLED: bool = True
    WORKSPACE_UPLOAD_MAX_BYTES: int = 20 * 1024 * 1024
    # Agent Harness 6 项防线默认预算：软预算强制优雅收尾，硬预算物理兜底。
    AGENT_SOFT_STEPS: int = 8
    AGENT_HARD_STEPS: int = 10
    AGENT_MAX_OUTPUT_TOKENS: int = 8192
    AGENT_MAX_TOKEN_BUDGET: int = 80_000
    AGENT_RUN_TIMEOUT_SECONDS: int = 240
    AGENT_TOOL_TIMEOUT_SECONDS: int = 30
    AGENT_MAX_READ_LINES: int = 150
    AGENT_MAX_READ_CHARS: int = 5000
    AGENT_MAX_EXEC_OUTPUT_CHARS: int = 6000
    AGENT_LARGE_FILE_OUTLINE_BYTES: int = 20 * 1024
    AGENT_MEMORY_MAX_CHARS: int = 6000
    # Agent 独立模型路由（留空则回退主 LLM_* 配置；可配置 Google Gemini OpenAI 兼容端点实现高低搭配）
    AGENT_LLM_BASE_URL: str = ""
    AGENT_LLM_API_KEY: str = ""
    AGENT_LLM_MODEL: str = ""
    AGENT_FAST_MODEL: str = ""
    # V3.1 融合演进配置：LangGraph 状态图编排、真实沙箱开关、DeepWiki 与有界深研约束
    AGENT_USE_LANGGRAPH: bool = True
    AGENT_USE_SANDBOX: bool = False
    REPO_WIKI_ENABLED_DEFAULT: bool = False
    REPO_WIKI_MAX_TRACE_STEPS: int = 3
    DEEP_RESEARCH_MAX_HOPS: int = 2
    DEEP_RESEARCH_MAX_SOURCES: int = 8
    DEEP_RESEARCH_SOURCE_MAX_CHARS: int = 6000
    # 可插拔外部搜索适配器（tavily / serper / brave；留空则走种子 URL 站内/关联页有界拓展）
    SEARCH_PROVIDER: str = ""
    SEARCH_API_KEY: str = ""
    SEARCH_API_BASE_URL: str = ""
    # 2C4G 轻量化优化：静态网页优先直连 HTTP + trafilatura 抓取，动态页/截图/验收再回退沙箱浏览器
    WEB_LIGHTWEIGHT_FETCH: bool = True
    WEB_LIGHTWEIGHT_TIMEOUT_SECONDS: int = 12

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[1] / ".env",
        env_file_encoding="utf-8-sig",
        extra="ignore",
    )

    def trusted_git_hosts(self) -> set[str]:
        """把逗号分隔的仓库主机配置转换为小写集合。"""
        return {host.strip().lower() for host in self.TRUSTED_GIT_HOSTS.split(",") if host.strip()}


settings = Settings()
