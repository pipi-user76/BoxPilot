import React, { useEffect, useRef, useState } from 'react';
import { tasksApi } from '../../api';
import type { TaskChatMessage, TaskRecord } from '../../types';
import { getTaskSummary } from './constants';

export interface TaskChatPanelProps {
  task: TaskRecord;
  title?: string;
  placeholder?: string;
  suggestions?: string[];
  draftPrompt?: { text: string; seq: number } | null;
  onJumpInspectionCheck?: (checkId: string) => void;
}

function normalizeAssistantText(content: string): string {
  if (content.startsWith('这张表共')) {
    const match = content.match(/^这张表共 ([\d,]+) 行 × ([\d,]+) 列，识别为([^，。]+)/);
    return match
      ? `${match[3]}，${match[1]} 行 × ${match[2]} 列。可以问趋势或列含义。`
      : '可以问趋势、列含义，或让我进一步分析。';
  }
  if (content.startsWith('这次共上传')) {
    const match = content.match(/^这次共上传 (\d+) 个数据集，合计 ([\d,]+) 行/);
    return match
      ? `${match[1]} 个数据集，共 ${match[2]} 行。可以问趋势或让我生成图表。`
      : '可以问某个数据集的趋势，或让我生成图表。';
  }
  return content;
}

function renderInlineFormatting(text: string): React.ReactNode[] {
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  const parts: React.ReactNode[] = [];
  let cursor = 0;
  let keyIdx = 0;

  for (const match of text.matchAll(pattern)) {
    const idx = match.index ?? 0;
    if (idx > cursor) {
      parts.push(text.slice(cursor, idx));
    }
    const token = match[0];
    if (token.startsWith('**')) {
      parts.push(<strong key={`b-${keyIdx++}`}>{token.slice(2, -2)}</strong>);
    } else {
      parts.push(<code key={`c-${keyIdx++}`}>{token.slice(1, -1)}</code>);
    }
    cursor = idx + token.length;
  }
  if (cursor < text.length) {
    parts.push(text.slice(cursor));
  }
  return parts;
}

interface InspectionIssueRef {
  id: string;
  check: string;
}

function extractInspectionCitations(content: string, task: TaskRecord): InspectionIssueRef[] {
  if (task.task_type !== 'WEB_ACCEPTANCE') return [];
  const summary = getTaskSummary(task);
  const issues = Array.isArray(summary.issues)
    ? (summary.issues as Array<Record<string, unknown>>)
    : [];
  const found = new Map<string, InspectionIssueRef>();
  for (const match of content.matchAll(/\[(I-\d{3})\]/g)) {
    const issueId = match[1];
    const hit = issues.find((item) => item.id === issueId);
    if (hit && typeof hit.check === 'string' && !found.has(issueId)) {
      found.set(issueId, { id: issueId, check: hit.check });
    }
  }
  return Array.from(found.values());
}

export const TaskChatPanel: React.FC<TaskChatPanelProps> = ({
  task,
  title = '就这份任务继续提问',
  placeholder = '输入针对任务产物的问题…',
  suggestions,
  draftPrompt,
  onJumpInspectionCheck,
}) => {
  const [messages, setMessages] = useState<TaskChatMessage[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [available, setAvailable] = useState(true);
  const [degradedReason, setDegradedReason] = useState<string | null>(null);
  const [question, setQuestion] = useState('');
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);

  const inputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const activeTaskIdRef = useRef(task.id);

  useEffect(() => {
    activeTaskIdRef.current = task.id;
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    setSendError(null);
    setAvailable(true);
    setDegradedReason(null);

    tasksApi
      .getChat(task.id)
      .then((data) => {
        if (cancelled || activeTaskIdRef.current !== task.id) return;
        setMessages(Array.isArray(data.messages) ? data.messages : []);
        setAvailable(data.available !== false);
        setDegradedReason(data.degraded_reason || null);
      })
      .catch((err: unknown) => {
        if (cancelled || activeTaskIdRef.current !== task.id) return;
        setLoadError(err instanceof Error ? err.message : '对话加载失败');
      })
      .finally(() => {
        if (!cancelled && activeTaskIdRef.current === task.id) {
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [task.id]);

  useEffect(() => {
    if (draftPrompt?.text) {
      setQuestion(draftPrompt.text);
      inputRef.current?.focus();
    }
  }, [draftPrompt]);

  useEffect(() => {
    if (listRef.current && messages.length > 1) {
      listRef.current.scrollTop = listRef.current.scrollHeight;
    }
  }, [messages, sending]);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = question.trim();
    if (!trimmed || sending || !available) return;

    const currentTaskId = task.id;
    setSending(true);
    setSendError(null);
    setQuestion('');

    const optimisticMsg: TaskChatMessage = {
      id: `local-${Date.now()}`,
      task_id: currentTaskId,
      role: 'user',
      content: trimmed,
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, optimisticMsg]);

    try {
      const data = await tasksApi.sendChat(currentTaskId, trimmed);
      if (activeTaskIdRef.current !== currentTaskId) return;
      if (Array.isArray(data.messages)) {
        setMessages(data.messages);
      } else if (data.reply) {
        setMessages((prev) => [...prev, data.reply!]);
      }
      if (data.available === false) {
        setAvailable(false);
        setDegradedReason(data.degraded_reason || '对话模型未配置');
      }
    } catch (err: unknown) {
      if (activeTaskIdRef.current !== currentTaskId) return;
      setSendError(err instanceof Error ? err.message : '提问失败');
    } finally {
      if (activeTaskIdRef.current === currentTaskId) {
        setSending(false);
      }
    }
  };

  const disabledReason = !available ? degradedReason || '对话模型未配置' : null;

  return (
    <section className="tp-chat" aria-label={title}>
      <div className="tp-section-header" style={{ marginBottom: 4 }}>
        <h3>{title}</h3>
      </div>

      {suggestions && suggestions.length > 0 && (
        <div className="tp-suggestions">
          {suggestions.map((item) => (
            <button
              key={item}
              type="button"
              className="tp-btn small"
              disabled={!available}
              onClick={() => {
                setQuestion(item);
                inputRef.current?.focus();
              }}
            >
              {item}
            </button>
          ))}
        </div>
      )}

      <div className="tp-chat-list" ref={listRef}>
        {loading && <p className="tp-note">正在加载对话…</p>}
        {loadError && <p className="tp-error-text">对话加载失败：{loadError}</p>}
        {!loading && !loadError && messages.length === 0 && available && (
          <p className="tp-note">暂无对话记录，可基于任务产物直接提问。</p>
        )}
        {messages.map((msg) => {
          const isAssistant = msg.role === 'assistant';
          const content = isAssistant ? normalizeAssistantText(msg.content || '') : msg.content || '';
          const citations = isAssistant ? extractInspectionCitations(content, task) : [];
          return (
            <div key={msg.id} className={`tp-chat-msg ${isAssistant ? 'is-assistant' : 'is-user'}`}>
              <span className="tp-chat-role">{isAssistant ? '助手' : '我'}</span>
              <div className="tp-chat-bubble">
                <div>{isAssistant ? renderInlineFormatting(content) : content}</div>
                {citations.length > 0 && onJumpInspectionCheck && (
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 6 }}>
                    {citations.map((cit) => (
                      <button
                        key={cit.id}
                        type="button"
                        className="tp-btn small"
                        onClick={() => onJumpInspectionCheck(cit.check)}
                      >
                        [{cit.id}] 查看证据
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          );
        })}
        {sending && <p className="tp-note">助手正在整理…</p>}
        {sendError && <p className="tp-error-text">提问失败：{sendError}</p>}
        {disabledReason && (
          <p className="tp-note" data-testid="chat-degraded-notice">
            {disabledReason}
          </p>
        )}
      </div>

      <form className="tp-chat-form" onSubmit={(e) => void handleSubmit(e)}>
        <input
          ref={inputRef}
          type="text"
          className="tp-chat-input"
          aria-label="提问输入框"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder={disabledReason || placeholder}
          title={disabledReason || ''}
          disabled={!available || sending}
          autoComplete="off"
        />
        <button type="submit" className="tp-btn primary small" disabled={!available || sending || !question.trim()}>
          发送
        </button>
      </form>
    </section>
  );
};
