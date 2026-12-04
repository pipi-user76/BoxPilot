import { render, screen } from '@testing-library/react';
import { MarkdownContent, normalizeMathDelimiters, safeLink } from '../components/MarkdownContent';
import { isMindmapSource, parseMermaidMindmap } from '../components/MindmapChart';
import { parseSafeChart } from '../features/workspace/chartSafety';

describe('shared content rendering', () => {
  it('renders Chinese tables, quotations and technical JSON without executing HTML', () => {
    const { container } = render(<MarkdownContent content={'## 结论\n\n| 字段 | 值 |\n| --- | --- |\n| 中文 | 12 |\n\n> 引用\n\n```json\n{"tool": "normal content"}\n```\n\n<script>alert(1)</script>\n\n![跟踪](https://example.com/pixel)'} />);
    expect(screen.getByRole('heading', { name: '结论' })).toBeInTheDocument();
    expect(screen.getByRole('table')).toHaveTextContent('中文');
    expect(container.querySelector('blockquote')).toHaveTextContent('引用');
    expect(container.querySelector('code')).toHaveTextContent('normal content');
    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('img')).toBeNull();
  });
  it('reparses incomplete streamed blocks when the full message arrives', () => {
    const { rerender } = render(<MarkdownContent content={'```ts\nconst 中文 = 1;'} />);
    expect(screen.getByText('const 中文 = 1;')).toBeInTheDocument();
    rerender(<MarkdownContent content={'```ts\nconst 中文 = 1;\n```\n\n## 完成'} />);
    expect(screen.getByRole('heading', { name: '完成' })).toBeInTheDocument();
  });
  it('blocks unsafe links and hostile chart options', () => {
    for (const url of ['javascript:alert(1)', 'file:///etc/passwd', 'data:text/html,a', '//evil.test']) expect(safeLink(url)).toBeUndefined();
    expect(safeLink('https://example.com/')).toBe('https://example.com/');
    expect(() => parseSafeChart('{"series":[{"type":"bar","data":[1,2]}]}')).not.toThrow();
    for (const option of [{ series: [{ type: 'custom' }] }, { series: [{ type: 'bar' }], tooltip: { formatter: '<img>' } }, { series: [{ type: 'bar', symbol: 'image://https://evil.test' }] }]) expect(() => parseSafeChart(JSON.stringify(option))).toThrow();
  });

  it('parses Mermaid mindmap syntax and renders it via the interactive ECharts mindmap card', () => {
    const mm = [
      'mindmap',
      '  root((BoxPilot))',
      '    技术栈与规模',
      '      Python 70 文件',
      '    核心模块',
      '      应用入口 · main.py',
    ].join('\n');
    expect(isMindmapSource(mm)).toBe(true);
    expect(isMindmapSource('flowchart TD\n  A --> B')).toBe(false);
    const tree = parseMermaidMindmap(mm);
    expect(tree).toEqual({
      name: 'BoxPilot',
      children: [
        { name: '技术栈与规模', children: [{ name: 'Python 70 文件' }] },
        { name: '核心模块', children: [{ name: '应用入口 · main.py' }] },
      ],
    });

    const { container } = render(<MarkdownContent content={`\`\`\`mermaid\n${mm}\n\`\`\``} />);
    const card = container.querySelector('[data-diagram-kind="echarts-mindmap"]');
    expect(card).toBeInTheDocument();
    expect(card).toHaveAttribute('data-mindmap-root', 'BoxPilot');
    expect(screen.getByRole('button', { name: '重置视图' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '放大查看' })).toBeInTheDocument();
  });

  it('renders inline and block LaTeX formulas from web digest outputs via KaTeX', () => {
    const md = [
      '- **自注意力公式**：原文明确给出 $$\\text{Attention}(Q, K, V) = \\text{softmax}\\left(\\frac{QK^T}{\\sqrt{d_k}}\\right)V$$，其中 $d_k$ 用于缩放点积防梯度爆炸。',
      '- **位置编码方式**：采用正弦/余弦函数生成固定式编码，公式为',
      '  $PE_{(pos, 2i)} = \\sin\\left(\\frac{pos}{10000^{2i/d_{\\text{model}}}}\\right)$,',
      '  $PE_{(pos, 2i+1)} = \\cos\\left(\\frac{pos}{10000^{2i/d_{\\text{model}}}}\\right)$,',
      '  并与词嵌入**直接相加**注入位置信息。',
      '',
      '\\[',
      'E = mc^2',
      '\\]',
      '',
      '标准行内写法 \\(\\alpha + \\beta = \\gamma\\) 也应正常渲染。',
    ].join('\n');

    const { container } = render(<MarkdownContent content={md} />);
    const katexNodes = container.querySelectorAll('.katex');
    expect(katexNodes.length).toBe(6);
    expect(container.querySelector('.katex-display')).toBeInTheDocument();
    expect(container.querySelectorAll('.katex-html').length).toBe(6);
    expect(container.querySelector('.katex-error')).toBeNull();
    // 剔除 KaTeX 隐藏的无障碍 MathML annotation 后，可见文本不应残留原始 LaTeX 指令或美元符
    const visibleClone = container.cloneNode(true) as HTMLElement;
    visibleClone.querySelectorAll('.katex-mathml').forEach((node) => node.remove());
    expect(visibleClone.textContent).not.toContain('\\text{Attention}');
    expect(visibleClone.textContent).not.toContain('\\sqrt{d_k}');
    expect(visibleClone.textContent).not.toContain('\\frac{pos}');
    expect(visibleClone.textContent).not.toContain('\\alpha');
    expect(visibleClone.textContent).not.toContain('$$');
    expect(visibleClone.textContent).toContain('用于缩放点积防梯度爆炸');
  });

  it('preserves code spans/blocks when normalizing LaTeX delimiters and degrades invalid math safely', () => {
    const sample = [
      '行内代码 `\\(x + y\\)` 和 `\\[z\\]` 与 `$d_k$` 不应被替换。',
      '',
      '```tex',
      '\\[a^2 + b^2 = c^2\\]',
      '\\(f(x) = x\\)',
      '```',
      '',
      '非法公式 $\\frac{1$ 不应崩溃。',
      '',
      '危险宏 $\\href{javascript:alert(1)}{click}$ 不应输出可执行链接。',
    ].join('\n');

    expect(normalizeMathDelimiters('`\\(x\\)` 与 \\(y\\)')).toBe('`\\(x\\)` 与 $y$');
    const { container } = render(<MarkdownContent content={sample} />);
    expect(container.textContent).toContain('\\(x + y\\)');
    expect(container.textContent).toContain('\\[a^2 + b^2 = c^2\\]');
    expect(container.textContent).toContain('不应崩溃');
    expect(container.querySelector('a[href^="javascript:"]')).toBeNull();
  });
});
