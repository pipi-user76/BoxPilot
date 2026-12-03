import { useEffect, useState } from 'react';
import type { WorkspaceStreamEvent } from '../../api/workspace';

const SKILLS: Record<string, string> = {
  'repo-wiki-guide': '仓库架构导读',
  'csv-data-analyst': '数据分析',
  'web-research-compare': '网页研究与对比',
  'task-evidence-investigator': '证据核查',
  'pdf-document-reader': '文档理解',
  'repository-capability-research': '仓库能力分析',
};

const TASKS: Record<string, string> = {
  CSV_ANALYSIS: '数据分析 Skill',
  WEB_DIGEST: '网页研究 Skill',
  WEB_COMPARE: '网页对比 Skill',
  REPO_CHECK: '仓库分析 Skill',
  WEB_ACCEPTANCE: '网页验收 Skill',
};

const TOOLS: Record<string, string> = {
  exec_python: 'Python 计算',
  read_file: '读取文件',
  inspect_outline: '检查结构',
  search_files: '检索资料',
  web_fetch_guarded: '抓取网页',
  web_search_optional: '搜索来源',
  repo_scan: '扫描仓库',
  publish_artifact: '发布产物',
  write_work_file: '写入文件',
  kb_search: '检索知识库',
  read_skill: '加载 Skill',
};

function clip(value: unknown, max = 120): string {
  const text = String(value ?? '').replace(/\s+/g, ' ').trim();
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

/** 仅按安全白名单提取命令行/工具参数摘要，不渲染未知键或敏感字段。 */
function formatToolCommand(name: string, args: Record<string, unknown>): string {
  if (name === 'exec_python') {
    const raw = String(args.code ?? args.script ?? args.command ?? '').trim();
    if (!raw) return 'python <sandbox>';
    const firstLines = raw
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line && !line.startsWith('#'))
      .slice(0, 2)
      .join(' ; ');
    return `python -c "${clip(firstLines || raw, 140)}"`;
  }
  if (name === 'execute_workflow') {
    const taskType = String(args.task_type || 'WORKFLOW');
    const params = (args.params && typeof args.params === 'object'
      ? args.params
      : {}) as Record<string, unknown>;
    const targets: string[] = [];
    if (typeof params.url === 'string' && params.url) targets.push(clip(params.url, 80));
    if (typeof params.repo_url === 'string' && params.repo_url) targets.push(clip(params.repo_url, 80));
    if (Array.isArray(params.urls) && params.urls.length) {
      targets.push(`${clip(params.urls[0], 60)}${params.urls.length > 1 ? ` (+${params.urls.length - 1})` : ''}`);
    }
    if (typeof params.mode === 'string' && params.mode) targets.push(`--mode ${params.mode}`);
    return targets.length ? `workflow ${taskType} ${targets.join(' ')}` : `workflow ${taskType}`;
  }
  if (name === 'read_file' || name === 'inspect_outline' || name === 'write_work_file' || name === 'publish_artifact') {
    const target = clip(args.filename ?? args.path ?? args.title ?? '', 90);
    const range =
      args.start_line !== undefined || args.end_line !== undefined
        ? `:${args.start_line ?? 1}-${args.end_line ?? ''}`
        : '';
    return target ? `${name} ${target}${range}` : name;
  }
  if (name === 'search_files' || name === 'kb_search' || name === 'web_search_optional') {
    const q = clip(args.query ?? args.pattern ?? args.keyword ?? '', 100);
    return q ? `${name} "${q}"` : name;
  }
  if (name === 'web_fetch_guarded' || name === 'repo_scan') {
    const target = clip(args.url ?? args.repo_url ?? args.path ?? '', 100);
    return target ? `${name} ${target}` : name;
  }
  if (name === 'read_skill') {
    const skillName = clip(args.skill_name ?? '', 60);
    return skillName ? `read_skill ${skillName}` : name;
  }
  const cmd = clip(args.command ?? args.cmd ?? '', 120);
  return cmd ? `${name} ${cmd}` : name;
}

interface ProgressRow {
  key: string;
  text: string;
  tool?: string;
  command?: string;
  status: string;
  duration?: number;
}

export function RunProgress({
  events,
  running,
  startedAt,
}: {
  events: WorkspaceStreamEvent[];
  running: boolean;
  startedAt: number;
}) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);

  const rows: ProgressRow[] = [];
  let phase = '识别任务';
  let skill = '';
  let queueMessage = '';

  for (const event of events) {
    const data = event.data;
    if (event.event === 'skill_activated') {
      skill = SKILLS[String(data.skill)] || String(data.skill);
      phase = `已匹配 ${skill}`;
    }
    if (event.event === 'graph_node' && data.node !== 'tools_node') {
      phase = data.node === 'wrapup_node' ? '汇总结果' : '规划下一步';
    }
    if (event.event === 'tool_call') {
      const toolName = String(data.name || '');
      const args = (data.arguments || {}) as Record<string, unknown>;
      const text =
        toolName === 'execute_workflow'
          ? `${TASKS[String(args.task_type)] || '任务 Skill'} · 调用执行程序`
          : TOOLS[toolName] || toolName || '执行操作';
      const command = formatToolCommand(toolName, args);
      rows.push({
        key: `tool-${data.step}`,
        text,
        tool: toolName || undefined,
        command,
        status: 'RUNNING',
      });
      phase = text;
    }
    if (event.event === 'tool_result') {
      const row = [...rows].reverse().find((r) => r.key === `tool-${data.step}`);
      if (row) {
        row.status = data.ok ? 'SUCCESS' : 'FAILED';
        row.duration = Number(data.duration_ms || 0);
      }
      phase = data.ok ? '整理输出' : '工具失败，继续处理';
      queueMessage = '';
    }
    if (event.event === 'execution_progress') {
      const key = `${data.task_id || 'run'}-${data.step_id || data.stage}`;
      const existing = rows.find((r) => r.key === key);
      const statusText = String(data.status || 'RUNNING');
      const command =
        typeof data.command === 'string' && data.command.trim()
          ? clip(data.command, 140)
          : undefined;
      const row: ProgressRow = {
        key,
        text: String(data.message || '执行中'),
        tool: typeof data.stage === 'string' && data.stage ? data.stage : undefined,
        command,
        status: statusText,
        duration: typeof data.duration_ms === 'number' ? data.duration_ms : undefined,
      };
      if (existing) {
        Object.assign(existing, {
          ...row,
          command: row.command ?? existing.command,
          tool: row.tool ?? existing.tool,
        });
      } else {
        rows.push(row);
      }
      if (data.stage === 'queue' || statusText === 'QUEUED') {
        queueMessage = statusText === 'QUEUED' ? row.text : '';
      }
      phase = row.text;
    }
  }

  if (!running && rows.length === 0) return null;
  const seconds = Math.max(0, Math.floor((now - startedAt) / 1000));

  return (
    <section className={`conversation-progress ${running && queueMessage ? 'is-queued' : ''}`} aria-label="执行过程">
      <div className="conversation-progress-heading">
        {running && <span className="bp-square-spinner" aria-label="执行中" />}
        <strong>{running ? phase : `已完成 ${rows.length} 步操作`}</strong>
        {skill && <span className="conversation-skill-chip">Skill · {skill}</span>}
        {running && (
          <time>
            已用 {seconds < 60 ? `${seconds} 秒` : `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`}
          </time>
        )}
      </div>
      {running && queueMessage && (
        <div className="conversation-queue-banner" role="status">
          <span className="conversation-queue-badge">排队中</span>
          <span>{queueMessage}</span>
        </div>
      )}
      {rows.length > 0 && (
        <details open={running}>
          <summary>{running ? `工具与命令（${rows.length}）` : `调用记录（${rows.length}）`}</summary>
          <ol className="conversation-cmd-list">
            {rows.map((row) => {
              const ok = ['SUCCESS', 'succeeded', 'done'].includes(row.status);
              const fail = ['FAILED', 'failed', 'CANCELLED'].includes(row.status);
              const inProgress = !ok && !fail;
              return (
                <li key={row.key} className={`conversation-cmd-item ${ok ? 'is-ok' : fail ? 'is-fail' : 'is-running'}`}>
                  <div className="conversation-cmd-head">
                    <span className="conversation-cmd-dot" aria-hidden="true">
                      {ok ? (
                        '✓'
                      ) : fail ? (
                        '!'
                      ) : inProgress && running ? (
                        <span className="bp-square-spinner is-sm" aria-label="步骤运行中" />
                      ) : (
                        '·'
                      )}
                    </span>
                    <span className="conversation-cmd-label">{row.text}</span>
                    {row.tool && <code className="conversation-tool-tag">{row.tool}</code>}
                    {row.duration !== undefined && (
                      <small>{(row.duration / 1000).toFixed(1)} 秒</small>
                    )}
                  </div>
                  {row.command && (
                    <div className="conversation-cmd-line" title={row.command}>
                      <span className="conversation-cmd-prompt" aria-hidden="true">$</span>
                      <code>{row.command}</code>
                    </div>
                  )}
                </li>
              );
            })}
          </ol>
        </details>
      )}
    </section>
  );
}
