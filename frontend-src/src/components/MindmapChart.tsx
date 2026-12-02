import { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import * as echarts from 'echarts';

export interface MindmapNode {
  name: string;
  children?: MindmapNode[];
}

const BRANCH_PALETTE = [
  { border: '#2b7d8c', bg: '#e9f3f5', line: '#7eb2bc', text: '#1d5661' },
  { border: '#2f7d68', bg: '#e9f4f0', line: '#7eb8a7', text: '#1f5949' },
  { border: '#9a6b2f', bg: '#f7f0e2', line: '#c7a677', text: '#6e4a1d' },
  { border: '#4a657a', bg: '#ecf1f5', line: '#8ea3b5', text: '#2f4556' },
  { border: '#7a5c78', bg: '#f3edf3', line: '#b299b0', text: '#563d55' },
  { border: '#667a45', bg: '#eff3e8', line: '#9eb082', text: '#45542d' },
];

function cleanNodeLabel(raw: string): string {
  let s = raw.trim();
  // 去掉 Mermaid mindmap 节点形状包装：root((...)), id[...], ((...)), ([...]), {{...}}, (...), [...]
  s = s.replace(/^[A-Za-z0-9_-]+\s*(?=[([{])/, '');
  const wrappers: Array<[string, string]> = [
    ['(((', ')))'],
    ['((', '))'],
    ['([', '])'],
    ['[(', ')]'],
    ['{{', '}}'],
    ['[[', ']]'],
    ['(', ')'],
    ['[', ']'],
    ['{', '}'],
  ];
  let changed = true;
  while (changed) {
    changed = false;
    for (const [l, r] of wrappers) {
      if (s.startsWith(l) && s.endsWith(r) && s.length > l.length + r.length) {
        s = s.slice(l.length, -r.length).trim();
        changed = true;
      }
    }
  }
  s = s.replace(/^["'`]+|["'`]+$/g, '').trim();
  return s;
}

export function isMindmapSource(source: string): boolean {
  for (const line of (source || '').split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('%%')) continue;
    return /^mindmap\b/i.test(trimmed);
  }
  return false;
}

export function parseMermaidMindmap(source: string): MindmapNode | null {
  const rows: Array<{ indent: number; label: string }> = [];
  let sawHeader = false;

  for (const rawLine of (source || '').split(/\r?\n/)) {
    const expanded = rawLine.replace(/\t/g, '  ');
    const trimmed = expanded.trim();
    if (!trimmed || trimmed.startsWith('%%')) continue;
    if (!sawHeader) {
      if (/^mindmap\b/i.test(trimmed)) {
        sawHeader = true;
        continue;
      }
      return null;
    }
    if (/^::(?:icon|class)\b/i.test(trimmed) || trimmed.startsWith(':::')) continue;
    const indent = expanded.length - expanded.trimStart().length;
    const label = cleanNodeLabel(trimmed);
    if (!label) continue;
    rows.push({ indent, label });
  }

  if (rows.length < 2) return null;

  const root: MindmapNode = { name: rows[0].label, children: [] };
  const stack: Array<{ indent: number; node: MindmapNode }> = [{ indent: rows[0].indent, node: root }];

  for (let i = 1; i < rows.length; i += 1) {
    const { indent, label } = rows[i];
    const node: MindmapNode = { name: label, children: [] };
    while (stack.length > 1 && indent <= stack[stack.length - 1].indent) {
      stack.pop();
    }
    const parent = stack[stack.length - 1].node;
    if (!parent.children) parent.children = [];
    parent.children.push(node);
    stack.push({ indent, node });
  }

  const prune = (n: MindmapNode): MindmapNode => {
    if (!n.children || n.children.length === 0) return { name: n.name };
    return { name: n.name, children: n.children.map(prune) };
  };
  return prune(root);
}

function countLeaves(node: MindmapNode): number {
  if (!node.children || node.children.length === 0) return 1;
  return node.children.reduce((acc, child) => acc + countLeaves(child), 0);
}

function styleTreeData(root: MindmapNode): Record<string, unknown> {
  const buildChild = (
    node: MindmapNode,
    depth: number,
    palette: (typeof BRANCH_PALETTE)[number],
  ): Record<string, unknown> => {
    const hasChildren = Boolean(node.children && node.children.length > 0);
    const shortLabel = node.name.length > 26 ? `${node.name.slice(0, 25)}…` : node.name;
    if (depth === 1) {
      return {
        name: shortLabel,
        fullName: node.name,
        itemStyle: {
          color: palette.border,
          borderColor: palette.border,
          borderWidth: 1.5,
        },
        lineStyle: {
          color: palette.line,
          width: 2,
          curveness: 0.45,
        },
        label: {
          position: 'left',
          verticalAlign: 'middle',
          align: 'right',
          distance: 8,
          backgroundColor: palette.bg,
          borderColor: palette.border,
          borderWidth: 1,
          borderRadius: 8,
          padding: [5, 10],
          color: palette.text,
          fontSize: 12.5,
          fontWeight: 600,
        },
        children: hasChildren ? node.children!.map((c) => buildChild(c, depth + 1, palette)) : undefined,
      };
    }
    return {
      name: shortLabel,
      fullName: node.name,
      itemStyle: {
        color: hasChildren ? palette.border : '#fdfbf6',
        borderColor: palette.border,
        borderWidth: 1.5,
      },
      lineStyle: {
        color: palette.line,
        width: 1.4,
        curveness: 0.45,
      },
      label: {
        position: hasChildren ? 'top' : 'right',
        verticalAlign: 'middle',
        align: hasChildren ? 'center' : 'left',
        distance: 8,
        backgroundColor: '#fdfbf6',
        borderColor: '#d5cebe',
        borderWidth: 1,
        borderRadius: 7,
        padding: [4, 9],
        color: '#22303c',
        fontSize: 12,
      },
      children: hasChildren ? node.children!.map((c) => buildChild(c, depth + 1, palette)) : undefined,
    };
  };

  return {
    name: root.name.length > 24 ? `${root.name.slice(0, 23)}…` : root.name,
    fullName: root.name,
    itemStyle: {
      color: '#274454',
      borderColor: '#274454',
      borderWidth: 2,
    },
    label: {
      position: 'left',
      verticalAlign: 'middle',
      align: 'right',
      distance: 10,
      backgroundColor: '#274454',
      borderColor: '#274454',
      borderWidth: 1,
      borderRadius: 10,
      padding: [7, 13],
      color: '#ffffff',
      fontSize: 13.5,
      fontWeight: 700,
    },
    children: (root.children || []).map((branch, idx) =>
      buildChild(branch, 1, BRANCH_PALETTE[idx % BRANCH_PALETTE.length]),
    ),
  };
}

function MindmapCanvas({
  tree,
  height,
  resetTick,
}: {
  tree: MindmapNode;
  height: number;
  resetTick: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);

  const styledData = useMemo(() => styleTreeData(tree), [tree]);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    let chart: echarts.ECharts | null = null;
    try {
      setFailed(false);
      chart = echarts.init(el, undefined, { renderer: 'svg' });
      chart.setOption({
        backgroundColor: 'transparent',
        tooltip: {
          trigger: 'item',
          triggerOn: 'mousemove',
          backgroundColor: '#22303c',
          borderColor: '#274454',
          textStyle: { color: '#fdfbf6', fontSize: 12 },
          formatter: (params: { data?: { fullName?: string; name?: string } }) =>
            String(params?.data?.fullName || params?.data?.name || ''),
        },
        series: [
          {
            type: 'tree',
            data: [styledData],
            orient: 'LR',
            edgeShape: 'curve',
            roam: true,
            scaleLimit: { min: 0.55, max: 2.2 },
            symbol: 'circle',
            symbolSize: 8,
            initialTreeDepth: 3,
            expandAndCollapse: true,
            animationDuration: 280,
            animationDurationUpdate: 320,
            top: '5%',
            bottom: '5%',
            left: '16%',
            right: '30%',
            emphasis: { focus: 'descendant' },
          },
        ],
      } as echarts.EChartsOption);
    } catch {
      setFailed(true);
      return;
    }

    let raf = 0;
    const onResize = () => {
      if (raf) cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => chart?.resize());
    };
    window.addEventListener('resize', onResize);
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(onResize) : null;
    ro?.observe(el);

    return () => {
      if (raf) cancelAnimationFrame(raf);
      window.removeEventListener('resize', onResize);
      ro?.disconnect();
      chart?.dispose();
    };
  }, [styledData, resetTick]);

  if (failed) {
    return (
      <div className="bp-mindmap-fallback">
        <strong>{tree.name}</strong>
        <ul>
          {(tree.children || []).map((branch) => (
            <li key={branch.name}>
              <strong>{branch.name}</strong>
              {branch.children && branch.children.length > 0 && (
                <span>：{branch.children.map((c) => c.name).join('、')}</span>
              )}
            </li>
          ))}
        </ul>
      </div>
    );
  }

  return (
    <div
      ref={ref}
      className="bp-mindmap-canvas"
      style={{ height: `${height}px` }}
      aria-label={`${tree.name} 交互式思维导图`}
    />
  );
}

export function MindmapChart({ source }: { source: string }) {
  const tree = useMemo(() => parseMermaidMindmap(source), [source]);
  const [expanded, setExpanded] = useState(false);
  const [resetTick, setResetTick] = useState(0);

  useEffect(() => {
    if (!expanded) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setExpanded(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [expanded]);

  if (!tree) {
    return (
      <pre>
        <code>{source}</code>
      </pre>
    );
  }

  const leaves = countLeaves(tree);
  const inlineHeight = Math.max(300, Math.min(620, leaves * 32 + 72));

  return (
    <div className="bp-diagram-card" data-diagram-kind="echarts-mindmap" data-mindmap-root={tree.name}>
      <div className="bp-diagram-bar">
        <span className="bp-diagram-title">全景思维导图 · 点击分支可折叠 · 支持滚轮缩放与拖拽</span>
        <div className="bp-diagram-actions">
          <button type="button" onClick={() => setResetTick((n) => n + 1)}>
            重置视图
          </button>
          <button type="button" onClick={() => setExpanded(true)}>
            放大查看
          </button>
        </div>
      </div>
      <MindmapCanvas tree={tree} height={inlineHeight} resetTick={resetTick} />
      {expanded &&
        createPortal(
          <div
            className="bp-diagram-lightbox"
            role="dialog"
            aria-modal="true"
            aria-label={`${tree.name} 全景思维导图放大视图`}
            onClick={(e) => {
              if (e.target === e.currentTarget) setExpanded(false);
            }}
          >
            <div className="bp-diagram-lightbox-panel">
              <div className="bp-diagram-bar">
                <span className="bp-diagram-title">{tree.name} · 全景思维导图</span>
                <div className="bp-diagram-actions">
                  <button type="button" onClick={() => setResetTick((n) => n + 1)}>
                    重置视图
                  </button>
                  <button type="button" onClick={() => setExpanded(false)}>
                    关闭
                  </button>
                </div>
              </div>
              <MindmapCanvas
                tree={tree}
                height={Math.max(520, Math.min(780, leaves * 38 + 90))}
                resetTick={resetTick}
              />
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}
