import { useEffect, useState } from 'react';
import type { WorkspaceStreamEvent } from '../../api/workspace';

const SKILLS: Record<string, string> = { 'repo-wiki-guide': '仓库架构导读', 'csv-data-analyst': '数据分析', 'web-research-compare': '网页研究与对比', 'task-evidence-investigator': '证据核查', 'pdf-document-reader': '文档理解', 'repository-capability-research': '仓库能力分析' };
const TASKS: Record<string, string> = { WEB_DIGEST: '网页研究 Skill', WEB_COMPARE: '网页对比 Skill', REPO_CHECK: '仓库分析 Skill', WEB_ACCEPTANCE: '网页验收 Skill' };
const TOOLS: Record<string, string> = { exec_python: '运行 Python 计算', read_file: '读取证据文件', inspect_outline: '核对资料结构', search_files: '定位相关资料', web_fetch_guarded: '采集网页', web_search_optional: '检索来源', repo_scan: '扫描仓库结构', publish_artifact: '发布成果', write_work_file: '编写报告', kb_search: '检索知识库', read_skill: '加载 Skill 规范' };
export function RunProgress({ events, running, startedAt }: { events: WorkspaceStreamEvent[]; running: boolean; startedAt: number }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { if (!running) return; const timer = window.setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(timer); }, [running]);
  const rows: Array<{ key: string; text: string; status: string; duration?: number }> = [];
  let phase = '正在识别任务与匹配 Skill';
  let skill = '';
  for (const event of events) {
    const data = event.data;
    if (event.event === 'skill_activated') { skill = SKILLS[String(data.skill)] || String(data.skill); phase = `已匹配 ${skill}`; }
    if (event.event === 'graph_node' && data.node !== 'tools_node') phase = data.node === 'wrapup_node' ? '汇总已有证据与结论' : '结合资料选择下一步操作';
    if (event.event === 'tool_call') {
      const args = (data.arguments || {}) as Record<string, unknown>;
      const text = data.name === 'execute_workflow' ? `${TASKS[String(args.task_type)] || '任务 Skill'} · 调用执行程序` : TOOLS[String(data.name)] || '核对资料与证据';
      rows.push({ key: `tool-${data.step}`, text, status: 'RUNNING' }); phase = text;
    }
    if (event.event === 'tool_result') { const row = [...rows].reverse().find(row => row.key === `tool-${data.step}`); if (row) { row.status = data.ok ? 'SUCCESS' : 'FAILED'; row.duration = Number(data.duration_ms || 0); } phase = data.ok ? '已取得程序结果，核对交付内容' : '操作失败，检查已有结果'; }
    if (event.event === 'execution_progress') {
      const key = `${data.task_id || 'run'}-${data.step_id || data.stage}`;
      const existing = rows.find(row => row.key === key);
      const row = { key, text: String(data.message || '检查执行状态'), status: String(data.status || 'RUNNING'), duration: typeof data.duration_ms === 'number' ? data.duration_ms : undefined };
      if (existing) Object.assign(existing, row); else rows.push(row);
      phase = row.text;
    }
  }
  if (!running && rows.length === 0) return null;
  const seconds = Math.max(0, Math.floor((now - startedAt) / 1000));
  return <section className="conversation-progress" aria-label="执行过程"><div className="conversation-progress-heading">{running && <span className="conversation-pulse" />}<strong>{running ? phase : '执行记录'}</strong>{running && <time>已用 {seconds < 60 ? `${seconds} 秒` : `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`}</time>}</div>
    {skill && <p className="conversation-skill">Skill · {skill}</p>}
    <details open={running}><summary>{running ? '操作与进展' : '查看操作与耗时'}</summary><ol>{rows.map(row => <li key={row.key}><span>{['SUCCESS', 'succeeded', 'done'].includes(row.status) ? '✓' : ['FAILED', 'failed', 'CANCELLED'].includes(row.status) ? '!' : running ? '◌' : '·'}</span> {row.text}{row.duration !== undefined && <small> · {(row.duration / 1000).toFixed(1)} 秒</small>}</li>)}</ol></details>
    {running && seconds >= 60 && <p className="conversation-wait-note">仍在处理，可切换其他会话；当前步骤与结果会保留。</p>}
  </section>;
}
