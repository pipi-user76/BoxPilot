import type { KbCitation, KbConversationSummary } from '../../types';

export interface NormalizedConversation {
  id: string;
  title: string;
  count: number;
  updatedAt: string;
}

export interface ChatTurn {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  citations?: KbCitation[];
  statusText?: string;
  streaming?: boolean;
  questionForRegen?: string;
}

export const DOC_KIND_LABELS: Record<string, string> = {
  web_digest: '网页整理',
  web_compare: '网页对比',
  items: '条目表',
  conversation: '对话',
  text: '文本',
};

export function normalizeConversation(raw: KbConversationSummary | Record<string, unknown>): NormalizedConversation {
  const rec = raw as Record<string, unknown>;
  const id = String(rec.id ?? rec.conversation_id ?? 'default');
  const title = String(rec.title ?? '未命名会话');
  const count = Number(rec.count ?? rec.message_count ?? 0);
  const updatedAt = String(rec.updated_at ?? rec.last_at ?? '');
  return { id, title, count: Number.isFinite(count) ? count : 0, updatedAt };
}

export interface StoredSelection {
  selected: Set<string>;
  known: Set<string>;
}

export function selectionStorageKey(kbId: string): string {
  return `kb.selection.${kbId}`;
}

export function readStoredSelection(kbId: string): StoredSelection | null {
  try {
    const raw = window.localStorage.getItem(selectionStorageKey(kbId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { selected?: unknown; known?: unknown };
    return {
      selected: new Set(Array.isArray(parsed.selected) ? parsed.selected.map(String) : []),
      known: new Set(Array.isArray(parsed.known) ? parsed.known.map(String) : []),
    };
  } catch {
    return null;
  }
}

export function writeStoredSelection(kbId: string, selected: Set<string>, known: Set<string>): void {
  try {
    window.localStorage.setItem(
      selectionStorageKey(kbId),
      JSON.stringify({
        selected: Array.from(selected),
        known: Array.from(known),
      }),
    );
  } catch {
    // Ignore storage quota errors
  }
}

export function escapeHtml(value: string): string {
  return String(value ?? '').replace(/[&<>"']/g, (char) => {
    const map: Record<string, string> = {
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;',
    };
    return map[char] || char;
  });
}

export function renderMarkdownHtml(text: string): string {
  const lines = escapeHtml(text).split(/\r?\n/);
  const html: string[] = [];
  let list: 'ul' | 'ol' | null = null;

  const closeList = () => {
    if (list) {
      html.push(`</${list}>`);
      list = null;
    }
  };

  const inline = (line: string) =>
    line
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\[(\d+)\]/g, '<span class="bp-kb-cite">[$1]</span>');

  for (const raw of lines) {
    const line = raw.trimEnd();
    if (!line.trim()) {
      closeList();
      continue;
    }
    const heading = line.match(/^#{2,4}\s+(.*)$/);
    if (heading) {
      closeList();
      html.push(`<h4>${inline(heading[1])}</h4>`);
      continue;
    }
    const bullet = line.match(/^\s*[-*]\s+(.*)$/);
    const ordered = line.match(/^\s*\d+[.)]\s+(.*)$/);
    if (bullet || ordered) {
      const tag = bullet ? 'ul' : 'ol';
      if (list !== tag) {
        closeList();
        html.push(`<${tag}>`);
        list = tag;
      }
      html.push(`<li>${inline((bullet || ordered)![1])}</li>`);
      continue;
    }
    closeList();
    html.push(`<p>${inline(line)}</p>`);
  }
  closeList();
  return html.join('');
}

export function buildExportMarkdown(kbName: string, turns: ChatTurn[]): string {
  const lines = [
    `# ${kbName || '知识库'} 问答记录`,
    '',
    `导出时间：${new Date().toLocaleString('zh-CN', { hour12: false })}`,
    '',
  ];
  for (const turn of turns) {
    if (turn.role === 'user') {
      lines.push(`## 问：${turn.text}`, '');
    } else {
      lines.push(`答：${turn.text}`, '');
      if (turn.citations && turn.citations.length > 0) {
        lines.push('引用资料：', '');
        for (const cite of turn.citations) {
          lines.push(`${cite.index}. ${cite.title}（${cite.url || '本地文档'}）`);
          if (cite.snippet) {
            lines.push(`   > ${cite.snippet.replace(/\n/g, ' ')}`);
          }
        }
        lines.push('');
      }
    }
  }
  return lines.join('\n');
}

export function setsEqual(a: Set<string>, b: Set<string>): boolean {
  if (a.size !== b.size) return false;
  for (const item of a) {
    if (!b.has(item)) return false;
  }
  return true;
}
