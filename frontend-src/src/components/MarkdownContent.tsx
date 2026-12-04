import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import ReactMarkdown from 'react-markdown';
import rehypeKatex from 'rehype-katex';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import 'katex/dist/katex.min.css';
import { isMindmapSource, MindmapChart } from './MindmapChart';
import { copyTextToClipboard } from '../utils/browser';
import './markdown.css';

const KATEX_OPTIONS = {
  strict: 'ignore' as const,
  throwOnError: false,
  trust: false,
  maxExpand: 1000,
  maxSize: 50,
};

function isEscaped(text: string, index: number): boolean {
  let backslashes = 0;
  for (let i = index - 1; i >= 0 && text[i] === '\\'; i -= 1) {
    backslashes += 1;
  }
  return backslashes % 2 === 1;
}

function findClosingDelimiter(text: string, from: number, closing: string): number {
  let pos = from;
  while (pos < text.length) {
    const idx = text.indexOf(closing, pos);
    if (idx === -1) return -1;
    if (!isEscaped(text, idx)) return idx;
    pos = idx + closing.length;
  }
  return -1;
}

/**
 * 将常见 LaTeX 分隔符 `\(...\)` 与 `\[...\]` 规范化为 remark-math 可识别的 `$...$` / `$$...$$`，
 * 同时严格跳过围栏代码块与行内代码，避免误伤代码文本。
 */
export function normalizeMathDelimiters(content: string): string {
  if (!content || (!content.includes('\\(') && !content.includes('\\['))) {
    return content;
  }

  let out = '';
  let i = 0;
  let fenceChar = '';
  let fenceLen = 0;
  let atLineStart = true;

  while (i < content.length) {
    if (atLineStart) {
      let j = i;
      while (j < content.length && (content[j] === ' ' || content[j] === '\t')) j += 1;
      const ch = content[j];
      if (ch === '`' || ch === '~') {
        let k = j;
        while (k < content.length && content[k] === ch) k += 1;
        const runLen = k - j;
        if (!fenceChar && runLen >= 3) {
          fenceChar = ch;
          fenceLen = runLen;
          const lineEnd = content.indexOf('\n', k);
          if (lineEnd === -1) {
            out += content.slice(i);
            break;
          }
          out += content.slice(i, lineEnd + 1);
          i = lineEnd + 1;
          atLineStart = true;
          continue;
        }
        if (fenceChar && ch === fenceChar && runLen >= fenceLen) {
          const lineEnd = content.indexOf('\n', k);
          const rest = lineEnd === -1 ? content.slice(k) : content.slice(k, lineEnd);
          if (/^[ \t\r]*$/.test(rest)) {
            fenceChar = '';
            fenceLen = 0;
            if (lineEnd === -1) {
              out += content.slice(i);
              break;
            }
            out += content.slice(i, lineEnd + 1);
            i = lineEnd + 1;
            atLineStart = true;
            continue;
          }
        }
      }
    }

    if (fenceChar) {
      const lineEnd = content.indexOf('\n', i);
      if (lineEnd === -1) {
        out += content.slice(i);
        break;
      }
      out += content.slice(i, lineEnd + 1);
      i = lineEnd + 1;
      atLineStart = true;
      continue;
    }

    const ch = content[i];

    // 跳过行内代码片段 `...`
    if (ch === '`') {
      let k = i;
      while (k < content.length && content[k] === '`') k += 1;
      const ticks = content.slice(i, k);
      const closeIdx = content.indexOf(ticks, k);
      if (closeIdx !== -1) {
        const segment = content.slice(i, closeIdx + ticks.length);
        out += segment;
        i = closeIdx + ticks.length;
        atLineStart = segment.endsWith('\n');
        continue;
      }
      out += ticks;
      i = k;
      atLineStart = false;
      continue;
    }

    // 处理 \[ ... \] 块级/行内数学公式
    if (ch === '\\' && content[i + 1] === '[' && !isEscaped(content, i)) {
      const closeIdx = findClosingDelimiter(content, i + 2, '\\]');
      if (closeIdx !== -1) {
        const expr = content.slice(i + 2, closeIdx).trim();
        if (expr) {
          const hasNewline = expr.includes('\n');
          const lineStartIdx = content.lastIndexOf('\n', i - 1) + 1;
          const beforeOnLine = content.slice(lineStartIdx, i).trim();
          const nextNl = content.indexOf('\n', closeIdx + 2);
          const afterOnLine = content.slice(closeIdx + 2, nextNl === -1 ? content.length : nextNl).trim();
          if (hasNewline || (!beforeOnLine && !afterOnLine)) {
            if (out.length > 0 && !out.endsWith('\n')) out += '\n';
            out += `$$\n${expr}\n$$`;
            if (closeIdx + 2 < content.length && content[closeIdx + 2] !== '\n') out += '\n';
          } else {
            out += `$$${expr}$$`;
          }
          i = closeIdx + 2;
          atLineStart = out.endsWith('\n');
          continue;
        }
      }
    }

    // 处理 \( ... \) 行内数学公式
    if (ch === '\\' && content[i + 1] === '(' && !isEscaped(content, i)) {
      const closeIdx = findClosingDelimiter(content, i + 2, '\\)');
      if (closeIdx !== -1) {
        const rawInner = content.slice(i + 2, closeIdx);
        const expr = rawInner.trim();
        if (expr && !/\n\s*\n/.test(rawInner)) {
          out += `$${expr}$`;
          i = closeIdx + 2;
          atLineStart = false;
          continue;
        }
      }
    }

    out += ch;
    atLineStart = ch === '\n';
    i += 1;
  }

  return out;
}

export function safeLink(value: string): string | undefined {
  // Model links must not navigate to host files, execute scripts or invoke mutations.
  try {
    if (/[\u0000-\u0020\u007f]/.test(value)) return undefined;
    const url = new URL(value);
    return ['https:', 'http:', 'mailto:'].includes(url.protocol) ? url.href : undefined;
  } catch { return undefined; }
}

let mermaidInitialized = false;

function MermaidBlock({ source }: { source: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const id = useId().replace(/[^a-z0-9]/gi, '');
  const [error, setError] = useState(false);
  const [svgMarkup, setSvgMarkup] = useState('');
  const [zoomed, setZoomed] = useState(false);

  const mindmap = isMindmapSource(source);

  useEffect(() => {
    if (mindmap) return;
    let cancelled = false;
    setError(false);
    setSvgMarkup('');
    void (async () => {
      try {
        if (source.length > 20000 || /(?:^|\n)\s*click\b|%%\{|javascript:|https?:\/\/|<script\b/i.test(source)) {
          throw new Error('unsupported');
        }
        const { default: mermaid } = await import('mermaid');
        if (!mermaidInitialized) {
          mermaid.initialize({
            startOnLoad: false,
            securityLevel: 'strict',
            suppressErrorRendering: true,
            maxEdges: 300,
            maxTextSize: 20000,
            theme: 'base',
            themeVariables: {
              background: '#fdfbf6',
              primaryColor: '#e9f3f5',
              primaryTextColor: '#22303c',
              primaryBorderColor: '#2b7d8c',
              secondaryColor: '#f2eee4',
              secondaryTextColor: '#22303c',
              secondaryBorderColor: '#c7beac',
              tertiaryColor: '#f7f0e2',
              tertiaryTextColor: '#22303c',
              tertiaryBorderColor: '#d9c39b',
              clusterBkg: '#f7f4ec',
              clusterBorder: '#bdd9df',
              lineColor: '#4b5b68',
              edgeLabelBackground: '#fdfbf6',
              fontFamily: "'Noto Sans SC', 'PingFang SC', 'Microsoft YaHei', system-ui, sans-serif",
              fontSize: '13px',
            },
            flowchart: {
              curve: 'basis',
              nodeSpacing: 34,
              rankSpacing: 44,
              padding: 14,
              useMaxWidth: true,
            },
          });
          mermaidInitialized = true;
        }
        await mermaid.parse(source);
        const result = await mermaid.render(`diagram${id}`, source);
        if (!cancelled) {
          setSvgMarkup(result.svg);
          if (ref.current) {
            // Only Mermaid's strict-mode output is inserted. Model HTML never reaches this path.
            ref.current.innerHTML = result.svg;
          }
        }
      } catch { if (!cancelled) setError(true); }
    })();
    return () => { cancelled = true; };
  }, [source, id, mindmap]);

  useEffect(() => {
    if (!zoomed) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setZoomed(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [zoomed]);

  if (mindmap) {
    return <MindmapChart source={source} />;
  }

  if (error) {
    return (
      <pre>
        <code>{source}</code>
        <small>流程图暂不可渲染，已保留源码。</small>
      </pre>
    );
  }

  return (
    <div className="bp-diagram-card" data-diagram-kind="mermaid">
      <div className="bp-diagram-bar">
        <span className="bp-diagram-title">架构与流程图</span>
        {svgMarkup && (
          <div className="bp-diagram-actions">
            <button type="button" onClick={() => setZoomed(true)}>
              放大查看
            </button>
          </div>
        )}
      </div>
      <div ref={ref} className="bp-mermaid" />
      {zoomed &&
        svgMarkup &&
        createPortal(
          <div
            className="bp-diagram-lightbox"
            role="dialog"
            aria-modal="true"
            aria-label="架构与流程图放大视图"
            onClick={(e) => {
              if (e.target === e.currentTarget) setZoomed(false);
            }}
          >
            <div className="bp-diagram-lightbox-panel">
              <div className="bp-diagram-bar">
                <span className="bp-diagram-title">架构与流程图</span>
                <div className="bp-diagram-actions">
                  <button type="button" onClick={() => setZoomed(false)}>
                    关闭
                  </button>
                </div>
              </div>
              <div
                className="bp-mermaid bp-mermaid-zoomed"
                // Strict-mode sanitized SVG generated by Mermaid
                dangerouslySetInnerHTML={{ __html: svgMarkup }}
              />
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}

function CodeBlock({ children, className }: { children?: React.ReactNode; className?: string }) {
  const source = String(children ?? '').replace(/\n$/, '');
  const [copied, setCopied] = useState(false);
  if (className === 'language-mermaid') return <MermaidBlock source={source} />;
  return <div className="bp-code-block"><button type="button" onClick={() => {
    void copyTextToClipboard(source).then((ok) => setCopied(ok));
  }}>{copied ? '已复制' : '复制代码'}</button><pre><code className={className}>{children}</code></pre></div>;
}

export function MarkdownContent({ content }: { content: string }) {
  const normalizedContent = useMemo(() => normalizeMathDelimiters(content), [content]);
  return <div className="bp-markdown"><ReactMarkdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[[rehypeKatex, KATEX_OPTIONS]]} skipHtml
    urlTransform={(url) => safeLink(url) ?? ''}
    components={{
      a: ({ href, children }) => href ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a> : <span>{children}</span>,
      img: ({ alt }) => <span className="bp-image-placeholder">[图片：{alt || '外部图片未自动加载'}]</span>,
      pre: ({ children }) => {
        const child = React.Children.toArray(children)[0];
        if (React.isValidElement<{ children?: React.ReactNode; className?: string }>(child)) return <CodeBlock {...child.props} />;
        return <pre>{children}</pre>;
      },
      table: ({ children }) => <div className="bp-table-scroll"><table>{children}</table></div>,
    }}>{normalizedContent}</ReactMarkdown></div>;
}
