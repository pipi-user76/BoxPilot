import React, { useEffect, useId, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import './markdown.css';

export function safeLink(value: string): string | undefined {
  // Model links must not navigate to host files, execute scripts or invoke mutations.
  try {
    if (/[\u0000-\u0020\u007f]/.test(value)) return undefined;
    const url = new URL(value);
    return ['https:', 'http:', 'mailto:'].includes(url.protocol) ? url.href : undefined;
  } catch { return undefined; }
}

function MermaidBlock({ source }: { source: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const id = useId().replace(/[^a-z0-9]/gi, '');
  const [error, setError] = useState(false);
  useEffect(() => {
    let cancelled = false;
    setError(false);
    void (async () => {
      try {
        if (source.length > 20000 || /\b(click|image)\b|%%\{|<|https?:/i.test(source)) throw new Error('unsupported');
        const { default: mermaid } = await import('mermaid');
        mermaid.initialize({ startOnLoad: false, securityLevel: 'strict', suppressErrorRendering: true, maxEdges: 300, maxTextSize: 20000 });
        await mermaid.parse(source);
        const result = await mermaid.render(`diagram${id}`, source);
        if (!cancelled && ref.current) {
          // Only Mermaid's strict-mode output is inserted. Model HTML never reaches this path.
          ref.current.innerHTML = result.svg;
        }
      } catch { if (!cancelled) setError(true); }
    })();
    return () => { cancelled = true; };
  }, [source, id]);
  return error ? <pre><code>{source}</code><small>流程图暂不可渲染，已保留源码。</small></pre> : <div ref={ref} className="bp-mermaid" />;
}

function CodeBlock({ children, className }: { children?: React.ReactNode; className?: string }) {
  const source = String(children ?? '').replace(/\n$/, '');
  const [copied, setCopied] = useState(false);
  if (className === 'language-mermaid') return <MermaidBlock source={source} />;
  return <div className="bp-code-block"><button type="button" onClick={() => {
    void navigator.clipboard?.writeText(source).then(() => setCopied(true)).catch(() => setCopied(false));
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
