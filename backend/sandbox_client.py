"""文件职责：统一封装 AIO Sandbox 的 Shell、文件和浏览器能力。

业务模板只能调用本类，不直接依赖 agent_sandbox SDK。所有方法都返回统一结构：
{success, data, error}，这样调度器无需理解 SDK 的异常和响应模型差异。
"""

from __future__ import annotations

import json
import re
import shlex
import threading
import time
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse

import httpx
from agent_sandbox import Sandbox

from backend.config import settings
from backend.validation import safe_relative_path, validate_http_url, validate_task_id


# 这是基础防线，不是完整隔离。正式环境仍应通过容器权限、网络和资源限制兜底。
_BLOCKED_COMMAND_PATTERNS = (
    re.compile(r"(^|[;&|]\s*)(sudo|su)(\s|$)"),
    re.compile(r"(^|[;&|]\s*)rm(\s|$)"),
    re.compile(r"(^|[;&|]\s*)(shutdown|reboot|halt|poweroff|mount|umount|nsenter|unshare)(\s|$)"),
    re.compile(r"\bchmod\s+[0-7]{3,4}\b"),
    re.compile(r"\bchown\b"),
    re.compile(r"\b(docker|podman)\b"),
    re.compile(r"\b(curl|wget)\b[^\n|]*\|\s*(sh|bash)\b"),
    re.compile(r"\bdd\s+if="),
)


class SandboxAdapter:
    """AIO Sandbox 适配器；把 SDK 请求转换为本项目统一结果结构。"""

    _inspection_env_ready: bool = False

    def __init__(
        self,
        base_url: str | None = None,
        work_root: str | None = None,
        default_timeout_s: int | None = None,
    ) -> None:
        self.base_url = base_url or settings.SANDBOX_URL
        self.work_root = work_root or settings.SANDBOX_WORK_ROOT
        self.default_timeout_s = default_timeout_s or settings.SANDBOX_TIMEOUT_SECONDS
        self.client_timeout_s = (
            max(
                self.default_timeout_s,
                settings.STEP_TIMEOUT_SECONDS,
                settings.REPO_INSTALL_TIMEOUT_SECONDS,
            )
            + 30
        )
        # 本地回环沙箱绝不走系统代理（避免 Windows 系统代理劫持 127.0.0.1:8080 返回 502）；
        # 统一配置 Keep-Alive 连接池与显式 connect=10s 超时，避免连接僵死或频繁重建。
        parsed_host = (urlparse(self.base_url).hostname or "").strip().lower()
        is_loopback = parsed_host in {"127.0.0.1", "localhost", "::1"}
        httpx_client = httpx.Client(
            timeout=httpx.Timeout(self.client_timeout_s, connect=10.0),
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=8, keepalive_expiry=60.0),
            trust_env=not is_loopback,
        )
        self.client = Sandbox(
            base_url=self.base_url,
            timeout=self.client_timeout_s,
            httpx_client=httpx_client,
        )
        # 缓存已确认存在的任务目录与验收运行环境，避免每次 exec_shell / inspect_webpage 重复远程往返。
        self._cache_lock = threading.Lock()
        self._ensured_dirs: set[str] = set()
        self._inspection_env_ready: bool = False

    def _get_cache_state(self) -> tuple[threading.Lock, set[str]]:
        lock = getattr(self, "_cache_lock", None)
        dirs = getattr(self, "_ensured_dirs", None)
        if lock is None or dirs is None:
            lock = threading.Lock()
            dirs = set()
            self._cache_lock = lock
            self._ensured_dirs = dirs
        return lock, dirs

    def _mark_dir_ensured(self, path: str) -> None:
        lock, dirs = self._get_cache_state()
        with lock:
            if len(dirs) >= 512:
                dirs.clear()
            dirs.add(path)

    def _is_dir_ensured(self, path: str) -> bool:
        lock, dirs = self._get_cache_state()
        with lock:
            return path in dirs

    def _forget_dir_ensured(self, path: str) -> None:
        lock, dirs = self._get_cache_state()
        with lock:
            dirs.discard(path)

    @staticmethod
    def _is_transient_transport_error(exc: Exception) -> bool:
        if isinstance(exc, (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError, httpx.ConnectTimeout)):
            return True
        msg = str(exc).lower()
        return any(tok in msg for tok in ("remoteprotocolerror", "server disconnected", "connection reset", "broken pipe"))

    def _call_with_retry(self, fn):
        """对幂等沙箱调用提供 1 次底层瞬态断线自动重连，降低偶发连接抖动失败率。"""
        try:
            return fn()
        except Exception as exc:
            if not self._is_transient_transport_error(exc):
                raise
            time.sleep(0.25)
            return fn()

    def health(self) -> dict[str, Any]:
        """探测沙箱服务并返回环境摘要，不暴露完整敏感配置。"""
        try:
            response = self.client.sandbox.get_context(
                request_options={
                    "timeout_in_seconds": max(1, int(settings.SANDBOX_HEALTH_TIMEOUT_SECONDS))
                }
            )
            if not response.success:
                return self._failure("SANDBOX_UNAVAILABLE", response.message or "sandbox health check failed")
            context = response.data if isinstance(response.data, str) else str(response.data)
            return {
                "success": True,
                "data": {"base_url": self.base_url, "context": context[:2000]},
                "error": None,
            }
        except Exception as exc:  # SDK can surface transport and validation errors
            return self._exception_failure(exc)

    def inspect_webpage(self, task_id: str, config: dict[str, Any]) -> dict[str, Any]:
        """仅验收 v2 使用；固定执行器与配置分别上传，参数不拼入命令。"""
        source = Path(__file__).with_name('inspection_worker.py')
        try:
            for result in (
                self.upload_file(task_id, source, 'inspection_worker.py'),
                self.write_text_file(task_id, 'inspection-input.json', json.dumps(config, ensure_ascii=False)),
            ):
                if not result['success']: return {'error':result['error']['message'],'views':{}}
            validate_task_id(task_id)
            if not getattr(self, "_inspection_env_ready", False):
                probe = (
                    self._exec_raw(
                        "/home/gem/boxpilot-inspection-venv/bin/python -c 'import playwright'",
                        exec_dir="/home/gem",
                        timeout_s=10,
                        check_exit=True,
                    )
                    if hasattr(self, "client")
                    else {"success": False}
                )
                if probe.get("success"):
                    self._inspection_env_ready = True
                else:
                    setup = Path(__file__).resolve().parents[1] / 'scripts/setup_inspection_sandbox.sh'
                    uploaded = self.write_text_file(task_id, 'setup-inspection.sh', setup.read_text(encoding='utf-8-sig').replace('\r\n','\n').replace('\r','\n'))
                    if not uploaded['success']:
                        return {'error': '检查环境准备脚本上传失败：'+uploaded['error']['message'], 'views': {}}
                    prepared = self.exec_shell('sh setup-inspection.sh', task_id, timeout_s=60)
                    if not prepared['success']:
                        return {'error': '检查环境未就绪，请管理员执行 scripts/setup_inspection_sandbox.sh：'+prepared['error']['message'], 'views': {}}
                    self._inspection_env_ready = True
            command='/home/gem/boxpilot-inspection-venv/bin/python inspection_worker.py inspection-input.json inspection-raw.json'
            result=self.exec_shell(command,task_id,timeout_s=170)
            if not result['success']: return {'error':result['error']['message'],'views':{}}
            result=self.read_text_file(task_id,'inspection-raw.json')
            if not result['success']:return {'error':result['error']['message'],'views':{}}
            data=result['data']
            return json.loads(data.get('content','') if isinstance(data,dict) else data)
        except Exception as exc:
            return {'error':f'检查执行器未完成：{type(exc).__name__}: {str(exc)[:500]}','views':{}}

    def task_workdir(self, task_id: str) -> str:
        """返回经过校验的任务工作目录，禁止调用方传入任意绝对路径。"""
        validate_task_id(task_id)
        return str(PurePosixPath(self.work_root) / task_id)

    def ensure_task_workspace(self, task_id: str, *, force: bool = False) -> dict[str, Any]:
        """创建任务目录并验证可写；沙箱实际用户为 gem，不能使用根目录 /workspace。"""
        workdir = self.task_workdir(task_id)
        if not force and self._is_dir_ensured(workdir):
            return {"success": True, "data": {"workdir": workdir, "cached": True}, "error": None}
        command = f"mkdir -p {shlex.quote(workdir)} && test -w {shlex.quote(workdir)}"
        res = self._exec_raw(command, exec_dir="/home/gem", timeout_s=15)
        if res["success"]:
            self._mark_dir_ensured(workdir)
        return res

    def _ensure_remote_dir(self, remote_dir: str) -> dict[str, Any]:
        if self._is_dir_ensured(remote_dir):
            return {"success": True, "data": {"dir": remote_dir, "cached": True}, "error": None}
        res = self._exec_raw(f"mkdir -p {shlex.quote(remote_dir)}", exec_dir="/home/gem", timeout_s=15)
        if res["success"]:
            self._mark_dir_ensured(remote_dir)
        return res

    def exec_shell(
        self,
        command: str,
        task_id: str,
        timeout_s: int | None = None,
        check_exit: bool = True,
    ) -> dict[str, Any]:
        """在任务目录执行命令；先做空命令和危险模式检查，再交给 SDK。"""
        if not command.strip():
            return self._failure("VALIDATION_ERROR", "command must not be empty")
        if self._is_blocked(command):
            return self._failure("COMMAND_BLOCKED", "command matches the restricted-command policy")

        workdir = self.task_workdir(task_id)
        was_cached = self._is_dir_ensured(workdir)
        workspace = self.ensure_task_workspace(task_id)
        if not workspace["success"]:
            return workspace
        result = self._exec_raw(
            command,
            exec_dir=workdir,
            timeout_s=timeout_s,
            check_exit=check_exit,
        )
        # 若容器重启导致已缓存目录消失，清缓存重创目录并重试 1 次
        if not result["success"] and was_cached:
            err_msg = str(((result.get("error") or {}).get("message")) or "").lower()
            if "no such file or directory" in err_msg or "chdir" in err_msg or "working directory" in err_msg:
                self._forget_dir_ensured(workdir)
                workspace = self.ensure_task_workspace(task_id, force=True)
                if workspace["success"]:
                    result = self._exec_raw(
                        command,
                        exec_dir=workdir,
                        timeout_s=timeout_s,
                        check_exit=check_exit,
                    )
        return result

    def write_text_file(self, task_id: str, relative_path: str, content: str) -> dict[str, Any]:
        """把文本写入沙箱任务目录，路径必须是任务内相对路径。"""
        try:
            relative = safe_relative_path(relative_path)
            remote_path = PurePosixPath(self.task_workdir(task_id)) / relative
            parent = str(remote_path.parent)
            mkdir = self._ensure_remote_dir(parent)
            if not mkdir["success"]:
                return mkdir
            response = self.client.file.write_file(
                file=str(remote_path),
                content=content,
                encoding="utf-8",
                request_options={"timeout_in_seconds": max(30, int(self.default_timeout_s))},
            )
            if not response.success:
                return self._failure("INTERNAL_ERROR", response.message or "file write failed")
            return {"success": True, "data": {"path": str(remote_path)}, "error": None}
        except Exception as exc:
            return self._exception_failure(exc)

    def read_text_file(self, task_id: str, relative_path: str) -> dict[str, Any]:
        """读取任务内文本文件；SDK 的缺失文件异常会转换为 FILE_NOT_FOUND。"""
        try:
            relative = safe_relative_path(relative_path)
            remote_path = PurePosixPath(self.task_workdir(task_id)) / relative
            response = self.client.file.read_file(
                file=str(remote_path),
                request_options={"timeout_in_seconds": max(30, int(self.default_timeout_s))},
            )
            if not response.success or response.data is None:
                return self._failure("FILE_NOT_FOUND", response.message or "file read failed")
            return {"success": True, "data": {"content": response.data.content, "path": str(remote_path)}, "error": None}
        except Exception as exc:
            failure = self._exception_failure(exc)
            if failure["error"]["code"] == "INTERNAL_ERROR":
                failure["error"] = {"code": "FILE_NOT_FOUND", "message": failure["error"]["message"]}
            return failure

    def upload_file(self, task_id: str, local_path: str | Path, relative_path: str) -> dict[str, Any]:
        """上传本地输入文件到任务目录，供 CSV 等模板使用。"""
        try:
            source = Path(local_path)
            if not source.is_file():
                return self._failure("FILE_NOT_FOUND", f"local file not found: {source}")
            relative = safe_relative_path(relative_path)
            remote_path = PurePosixPath(self.task_workdir(task_id)) / relative
            parent = str(remote_path.parent)
            mkdir = self._ensure_remote_dir(parent)
            if not mkdir["success"]:
                return mkdir
            payload = source.read_bytes()
            response = self.client.file.upload_file(
                file=(source.name, payload, "application/octet-stream"),
                path=str(remote_path),
                request_options={"timeout_in_seconds": max(60, int(self.default_timeout_s))},
            )
            if not response.success:
                return self._failure("INTERNAL_ERROR", response.message or "file upload failed")
            return {"success": True, "data": {"path": str(remote_path), "bytes": len(payload)}, "error": None}
        except Exception as exc:
            return self._exception_failure(exc)

    def download_file(self, task_id: str, relative_path: str, local_path: str | Path) -> dict[str, Any]:
        """按块下载沙箱文件，空文件会返回 ARTIFACT_EMPTY。"""
        try:
            relative = safe_relative_path(relative_path)
            remote_path = PurePosixPath(self.task_workdir(task_id)) / relative
            target = Path(local_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("wb") as stream:
                for chunk in self.client.file.download_file(
                    path=str(remote_path),
                    request_options={"timeout_in_seconds": max(60, int(self.default_timeout_s))},
                ):
                    stream.write(chunk)
            size = target.stat().st_size
            if size <= 0:
                return self._failure("ARTIFACT_EMPTY", "downloaded file is empty")
            return {"success": True, "data": {"path": str(target), "bytes": size}, "error": None}
        except Exception as exc:
            return self._exception_failure(exc)

    def navigate(self, url: str, timeout_s: int | None = None) -> dict[str, Any]:
        """打开 HTTP/HTTPS 页面；页面加载失败不会伪装成成功。"""
        try:
            validate_http_url(url)
            effective_timeout = timeout_s or self.default_timeout_s
            response = self.client.browser_page.navigate(
                url=url,
                wait_until="domcontentloaded",
                timeout=effective_timeout,
                request_options={"timeout_in_seconds": int(effective_timeout) + 15},
            )
            if not response.success:
                return self._failure("COMMAND_FAILED", response.message or "browser navigation failed")
            return {"success": True, "data": response.data or {}, "error": None}
        except Exception as exc:
            return self._exception_failure(exc)

    def get_page_text(self) -> dict[str, Any]:
        """读取当前页面可见文本，供网页资料整理和验收模板使用。"""
        try:
            response = self._call_with_retry(
                lambda: self.client.browser_page.get_text(
                    request_options={"timeout_in_seconds": 30}
                )
            )
            if not response.success:
                return self._failure("COMMAND_FAILED", response.message or "page text extraction failed")
            text = response.data if isinstance(response.data, str) else str(response.data or "")
            return {"success": True, "data": {"text": text}, "error": None}
        except Exception as exc:
            return self._exception_failure(exc)

    def get_page_markdown(self) -> dict[str, Any]:
        """用 Readability 提取正文并转成 Markdown，去掉 SDK 附加的标题前缀。

        SDK 返回的 markdown 形如 "Title: <标题>\nContent:\n<正文>"，前缀对正文预览是噪声，
        因此在适配层统一剥离；标题单独返回，报告和页面结论仍可使用。
        """
        try:
            response = self._call_with_retry(
                lambda: self.client.browser_page.get_markdown(
                    request_options={"timeout_in_seconds": 30}
                )
            )
            if not response.success:
                return self._failure("COMMAND_FAILED", response.message or "page markdown extraction failed")
            data = response.data if isinstance(response.data, dict) else {"markdown": response.data}
            title = str(data.get("title") or "").strip()
            markdown = str(data.get("markdown") or "").strip()
            if markdown.startswith("Title:"):
                _, _, body = markdown.partition("Content:")
                if body.strip():
                    markdown = body.strip()
            return {"success": True, "data": {"title": title, "markdown": markdown}, "error": None}
        except Exception as exc:
            return self._exception_failure(exc)

    def get_page_html(self, max_chars: int = 2_000_000) -> dict[str, Any]:
        """返回当前页面的原始 DOM，供本机 trafilatura 做正文提取。"""
        try:
            response = self._call_with_retry(
                lambda: self.client.browser_page.evaluate(
                    expression="document.documentElement.outerHTML",
                    request_options={"timeout_in_seconds": 30},
                )
            )
            if not response.success:
                return self._failure("COMMAND_FAILED", response.message or "page html extraction failed")
            html = response.data if isinstance(response.data, str) else str(response.data or "")
            truncated = len(html) > max_chars
            html = html[:max_chars]
            return {"success": True, "data": {"html": html, "truncated": truncated}, "error": None}
        except Exception as exc:
            return self._exception_failure(exc)

    def evaluate(self, expression: str) -> dict[str, Any]:
        """在页面上下文执行一段 JS，返回 JSON 解析后的结果。

        用于结构化抽取：把页面里重复的条目块读成数组，而不是只拿整页文本。
        """
        try:
            response = self._call_with_retry(
                lambda: self.client.browser_page.evaluate(
                    expression=expression,
                    request_options={"timeout_in_seconds": 30},
                )
            )
            if not response.success:
                return self._failure("COMMAND_FAILED", response.message or "page evaluate failed")
            raw = response.data
            if isinstance(raw, (dict, list)):
                return {"success": True, "data": raw, "error": None}
            text = str(raw or "").strip()
            try:
                value = json.loads(text) if text else None
            except json.JSONDecodeError:
                value = text
            return {"success": True, "data": value, "error": None}
        except Exception as exc:
            return self._exception_failure(exc)

    def take_screenshot(self, save_path: str | Path, full_page: bool = False) -> dict[str, Any]:
        """消费截图流的每一个字节块并写入本地文件，最后校验文件非空。"""
        try:
            target = Path(save_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("wb") as stream:
                for chunk in self.client.browser_page.screenshot(
                    full_page=full_page,
                    format="png",
                    request_options={"timeout_in_seconds": max(30, int(self.default_timeout_s))},
                ):
                    stream.write(chunk)
            size = target.stat().st_size
            if size <= 0:
                return self._failure("ARTIFACT_EMPTY", "screenshot output is empty")
            return {"success": True, "data": {"path": str(target), "bytes": size}, "error": None}
        except Exception as exc:
            return self._exception_failure(exc)

    def _exec_raw(
        self,
        command: str,
        exec_dir: str,
        timeout_s: int | None = None,
        check_exit: bool = True,
    ) -> dict[str, Any]:
        """底层命令执行；集中处理 SDK 状态、退出码、超时和输出截断。"""
        timeout = timeout_s or self.default_timeout_s
        started = time.monotonic()
        try:
            response = self.client.shell.exec_command(
                command=command,
                exec_dir=exec_dir,
                timeout=timeout,
                hard_timeout=timeout,
                strict=True,
                truncate=True,
                request_options={"timeout_in_seconds": int(timeout) + 15},
            )
            if not response.success or response.data is None:
                return self._failure("COMMAND_FAILED", response.message or "shell command failed")

            data = response.data
            status = getattr(data, "status", None)
            status_value = getattr(status, "value", status)
            output = getattr(data, "output", None) or ""
            exit_code = getattr(data, "exit_code", None)
            duration_ms = int((time.monotonic() - started) * 1000)
            if status_value in {"hard_timeout", "no_change_timeout", "timeout", "running"}:
                return self._failure(
                    "TIMEOUT",
                    f"command timed out: {status_value}",
                    partial_output=output[-4000:],
                    exit_code=exit_code,
                    signal="timeout",
                    duration_ms=duration_ms,
                    timed_out=True,
                )
            if check_exit and exit_code is None and str(status_value or "").lower() not in {"completed", "none", ""}:
                return self._failure(
                    "COMMAND_FAILED",
                    f"command did not complete cleanly (status={status_value}): {output[-1000:]}",
                    partial_output=output[-4000:],
                    exit_code=exit_code,
                    duration_ms=duration_ms,
                )
            if check_exit and exit_code not in {None, 0}:
                # 137/143 通常是被 kill 或超时终止；与普通失败区分，便于前端给不同建议。
                killed = exit_code in {137, 143} or exit_code < 0
                return self._failure(
                    "STEP_KILLED" if killed else "COMMAND_FAILED",
                    f"command exited with code {exit_code}: {output[-1000:]}",
                    partial_output=output[-4000:],
                    exit_code=exit_code,
                    signal="killed" if killed else None,
                    duration_ms=duration_ms,
                )
            return {
                "success": True,
                "data": {"output": output, "exit_code": exit_code, "status": str(status_value)},
                "error": None,
            }
        except Exception as exc:
            return self._exception_failure(exc)

    @staticmethod
    def _is_blocked(command: str) -> bool:
        """检查命令是否命中危险模式；业务层仍应只发送固定模板命令。"""
        return any(pattern.search(command) for pattern in _BLOCKED_COMMAND_PATTERNS)

    @staticmethod
    def _failure(code: str, message: str, **extra: Any) -> dict[str, Any]:
        """构造统一失败结果；extra 用于带出超时/被杀时的退出码和部分输出。"""
        error = {"code": code, "message": message, **extra}
        return {"success": False, "data": None, "error": error}

    def _exception_failure(self, exc: Exception) -> dict[str, Any]:
        """把网络、超时、文件权限等异常归类为项目错误码。"""
        message = str(exc)
        lowered = message.lower()
        if isinstance(exc, httpx.TimeoutException) or "timeout" in lowered or "timed out" in lowered:
            return self._failure("TIMEOUT", message)
        if isinstance(exc, httpx.ConnectError) or "connection refused" in lowered or "connect" in lowered:
            return self._failure("SANDBOX_UNAVAILABLE", message)
        if "permission" in lowered or "not found" in lowered or "no such file" in lowered:
            return self._failure("FILE_NOT_FOUND", message)
        return self._failure("INTERNAL_ERROR", message)


sandbox_adapter = SandboxAdapter()
