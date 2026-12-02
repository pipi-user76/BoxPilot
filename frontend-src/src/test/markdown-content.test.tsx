import { render, screen } from '@testing-library/react';
import { MarkdownContent, safeLink } from '../components/MarkdownContent';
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
});
