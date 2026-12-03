import React, { useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { isMindmapSource, MindmapChart } from './MindmapChart';
import { copyTextToClipboard } from '../utils/browser';
import './markdown.css';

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
  return <div className="bp-markdown"><ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml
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
    }}>{content}</ReactMarkdown></div>;
}
