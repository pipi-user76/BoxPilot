import { Link } from 'react-router-dom';
import React, { useEffect, useRef, useState } from 'react';
import type { KnowledgeBaseRecord } from '../../types';
import { MarkdownContent, safeLink } from '../../components/MarkdownContent';
import { type ChatTurn } from './kbUtils';

export interface KbChatPaneProps {
  currentKb: KnowledgeBaseRecord | null;
  turns: ChatTurn[];
  question: string;
  onQuestionChange: (value: string) => void;
  useHistory: boolean;
  onUseHistoryChange: (value: boolean) => void;
  streaming: boolean;
  hint: string;
  scopeLabel: string;
  isSelectionDirty: boolean;
  docsOpen: boolean;
  onToggleDocs: () => void;
  onOpenDocs: () => void;
  onBackToSessions: () => void;
  onAsk: (question: string) => Promise<void>;
  onStop: () => void;
  onExport: () => void;
  onCopy: (text: string) => void;
  onUploadFile: (file: File) => Promise<void>;
  onOpenCreateKb: () => void;
}

const SUGGESTIONS = [
  '总结这批资料的主要结论',
  '这些资料之间有哪些关键差异？',
  '这些资料分别来自哪里？',
];

export const KbChatPane: React.FC<KbChatPaneProps> = ({
  currentKb,
  turns,
  question,
  onQuestionChange,
  useHistory,
  onUseHistoryChange,
  streaming,
  hint,
  scopeLabel,
  isSelectionDirty,
  docsOpen,
  onToggleDocs,
  onOpenDocs,
  onBackToSessions,
  onAsk,
  onStop,
  onExport,
  onCopy,
  onUploadFile,
  onOpenCreateKb,
}) => {
  const [dragging, setDragging] = useState(false);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView?.({ behavior: 'smooth' });
  }, [turns.length]);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = question.trim();
    if (!trimmed || !currentKb || streaming) return;
    onQuestionChange('');
    await onAsk(trimmed);
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      const trimmed = question.trim();
      if (!trimmed || !currentKb || streaming) return;
      onQuestionChange('');
      void onAsk(trimmed);
    }
  };

  const handleDrop = (event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    const file = event.dataTransfer?.files?.[0];
    if (file && currentKb) {
      void onUploadFile(file);
    }
  };

  return (
    <section
      className={`bp-kb-chat ${dragging ? 'is-drag' : ''}`}
      aria-label="知识库问答"
      onDragEnter={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={handleDrop}
    >
      <div className="bp-kb-chat-bar">
        {currentKb && <Link className="bp-btn small" to={`/agent?knowledge=${encodeURIComponent(currentKb.id)}`}>基于此知识库开展工作</Link>}
        <button
          type="button"
          className="bp-btn small bp-kb-mobile-back"
          aria-label="返回会话列表"
          onClick={onBackToSessions}
        >
          ← 会话
        </button>

        <button
          type="button"
          className={`bp-kb-scope-pill ${isSelectionDirty ? 'is-dirty' : ''}`}
          data-testid="kb-scope-pill"
          onClick={onOpenDocs}
        >
          {scopeLabel}
        </button>

        <label className="bp-kb-history-toggle">
          <input
            type="checkbox"
            checked={useHistory}
            onChange={(e) => onUseHistoryChange(e.target.checked)}
          />
          <span>结合历史对话</span>
        </label>

        <button
          type="button"
          className="bp-btn small"
          disabled={turns.length === 0}
          onClick={onExport}
        >
          导出 Markdown
        </button>

        <button
          type="button"
          className="bp-btn small"
          aria-expanded={docsOpen}
          onClick={onToggleDocs}
        >
          {docsOpen ? '收起文档' : '文档管理'}
        </button>
      </div>

      <div className="bp-kb-messages" data-testid="kb-messages">
        {!currentKb ? (
          <div className="bp-kb-chat-empty">
            <h3>还没有知识库</h3>
            <p>新建一个知识库，上传 PDF / TXT / Markdown 文档或从任务详情存入结果。</p>
            <button type="button" className="bp-btn primary" onClick={onOpenCreateKb}>
              新建知识库
            </button>
          </div>
        ) : turns.length === 0 ? (
          <div className="bp-kb-chat-empty">
            <h3>从一个问题开始</h3>
            <p>检索范围仅限当前知识库所选文档，支持跨任务提问与引用溯源。</p>
            <div className="bp-kb-suggestions">
              {SUGGESTIONS.map((item) => (
                <button
                  key={item}
                  type="button"
                  className="bp-kb-suggestion"
                  onClick={() => onQuestionChange(item)}
                >
                  {item}
                </button>
              ))}
            </div>
          </div>
        ) : (
          turns.map((turn) => (
            <article key={turn.id} className={`bp-kb-msg ${turn.role}`}>
              <div className="bp-kb-role">{turn.role === 'user' ? '你' : '助手'}</div>
              <div className="bp-kb-bubble">
                {turn.role === 'user' ? (
                  turn.text
                ) : turn.text ? (
                  <MarkdownContent content={turn.text} />
                ) : (
                  <span className="bp-kb-status-line">{turn.statusText || '正在连接知识库…'}</span>
                )}
              </div>

              {turn.role === 'assistant' && turn.citations && turn.citations.length > 0 && (
                <details className="bp-kb-sources" data-testid="kb-citations">
                  <summary>来源 {turn.citations.length}</summary>
                  <ol>
                    {turn.citations.map((cite) => (
                      <li
                        key={`${cite.document_id}-${cite.index}`}
                        className={cite.used === false ? 'is-unused' : ''}
                      >
                        <div>
                          {safeLink(cite.url || '') ? (
                            <a href={safeLink(cite.url || '')} target="_blank" rel="noreferrer">
                              {cite.title || '文档'}
                            </a>
                          ) : (
                            <span>{cite.title || '文档'}</span>
                          )}
                          {cite.heading ? ` · ${cite.heading}` : ''}
                        </div>
                        {cite.snippet && <p className="bp-kb-source-snippet">{cite.snippet}</p>}
                      </li>
                    ))}
                  </ol>
                </details>
              )}

              {turn.role === 'assistant' && !turn.streaming && turn.text && (
                <div className="bp-kb-msg-actions">
                  <button
                    type="button"
                    className="bp-link-btn"
                    onClick={() => onCopy(turn.text)}
                  >
                    复制
                  </button>
                  {turn.questionForRegen && (
                    <button
                      type="button"
                      className="bp-link-btn"
                      disabled={streaming}
                      onClick={() => void onAsk(turn.questionForRegen!)}
                    >
                      重生成
                    </button>
                  )}
                </div>
              )}
            </article>
          ))
        )}
        <div ref={messagesEndRef} />
      </div>

      <form className="bp-kb-composer" onSubmit={(e) => void handleSubmit(e)}>
        {hint && (
          <div className="bp-kb-hint" role="status" data-testid="kb-hint">
            {hint}
          </div>
        )}
        <div className="bp-kb-ask-row">
          <textarea
            aria-label="输入问题"
            placeholder={
              currentKb ? '输入问题，Enter 发送，Shift + Enter 换行（支持拖拽文档上传）' : '请先创建知识库'
            }
            rows={2}
            disabled={!currentKb || streaming}
            value={question}
            onChange={(e) => onQuestionChange(e.target.value)}
            onKeyDown={handleKeyDown}
          />
          {streaming ? (
            <button type="button" className="bp-btn danger" onClick={onStop}>
              停止生成
            </button>
          ) : (
            <button
              type="submit"
              className="bp-btn primary"
              disabled={!currentKb || !question.trim()}
            >
              发送
            </button>
          )}
        </div>
      </form>
    </section>
  );
};
