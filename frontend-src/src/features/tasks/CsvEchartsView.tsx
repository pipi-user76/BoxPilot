import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as echarts from 'echarts';
import type { Artifact, TaskRecord } from '../../types';
import { CSV_TABLE_KINDS, getTaskSummary, targetLabel } from './constants';
import { TaskChatPanel } from './TaskChatPanel';

const DEFAULT_PALETTE = ['#466F87', '#78B6C8', '#F2D98E', '#E48578', '#98AF1E'];
const SVG_NS = 'http://www.w3.org/2000/svg';

interface CsvViewOption {
  id: string;
  label: string;
  enabled: boolean;
  reason?: string;
}

interface CsvColumnRole {
  name?: string;
  role?: string;
  type?: string;
  missing?: number;
}

interface CsvDatasetSummary {
  name?: string;
  rows?: number;
  columns?: number;
  completeness?: number;
  duplicate_rows?: number;
  table_kind?: string;
  recommended_view?: string;
  view_options?: CsvViewOption[];
  charts?: Record<string, Record<string, unknown>>;
  column_roles?: CsvColumnRole[] | Record<string, string>;
  insight?: string;
}

interface TreeNode {
  name?: string;
  value?: string | number;
  children?: TreeNode[];
}

function resolvePalette(summary: Record<string, unknown>): string[] {
  const raw = Array.isArray(summary.palette) ? summary.palette : [];
  return DEFAULT_PALETTE.map((fallback, idx) =>
    /^#[0-9a-f]{6}$/i.test(String(raw[idx] || '')) ? String(raw[idx]) : fallback,
  );
}

function safeChartName(text: string): string {
  return (
    String(text || 'chart')
      .replace(/[^\w\u4e00-\u9fa5-]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 60) || 'chart'
  );
}

function mapEchartsTree(node: TreeNode): Record<string, unknown> {
  const label = node.value ? `${node.name ?? ''}：${node.value}` : node.name ?? '';
  return {
    name: String(label),
    children: (node.children || []).map(mapEchartsTree),
  };
}

export function buildCsvEchartsOption(
  view: string,
  chart: Record<string, unknown>,
  colors: string[],
): echarts.EChartsOption | null {
  const axisColor = '#64748b';
  const lineColor = '#e2e8f0';
  const textStyle = {
    fontFamily: '"Segoe UI", "Microsoft YaHei", sans-serif',
    fontSize: 13,
    color: '#334155',
  };
  const tooltip = {
    backgroundColor: 'rgba(15, 23, 42, 0.92)',
    borderWidth: 0,
    textStyle: { color: '#f8fafc', fontSize: 13 },
    extraCssText: 'border-radius:8px;padding:8px 10px;',
  };
  const legend = {
    top: 6,
    type: 'scroll' as const,
    itemWidth: 14,
    itemHeight: 10,
    textStyle: { fontSize: 13, color: '#1e293b' },
  };

  if (view === 'line') {
    const rawSeries = Array.isArray(chart.series)
      ? (chart.series as Array<{ name?: string; points?: Array<[unknown, unknown]> }>)
      : [];
    const series = rawSeries.filter((item) => item.points && item.points.length > 0);
    const labels = series[0]?.points?.map((p) => String(p[0])) || [];
    return {
      animation: false,
      color: colors,
      textStyle,
      tooltip: { ...tooltip, trigger: 'axis' },
      legend,
      grid: { left: 68, right: 32, top: 54, bottom: 48 },
      xAxis: {
        type: 'category',
        data: labels,
        boundaryGap: false,
        axisLine: { lineStyle: { color: lineColor } },
        axisTick: { show: false },
        axisLabel: { fontSize: 12, color: axisColor },
      },
      yAxis: {
        type: 'value',
        scale: true,
        axisLabel: { fontSize: 12, color: axisColor },
        splitLine: { lineStyle: { color: lineColor } },
      },
      series: series.map((item) => ({
        name: item.name || '数值',
        type: 'line',
        data: (item.points || []).map((p) => Number(p[1])),
        symbol: 'circle',
        symbolSize: 6,
        lineStyle: { width: 2.4 },
        emphasis: { focus: 'series' },
      })),
    };
  }

  if (view === 'bar' || view === 'profile_bar') {
    const items = (
      Array.isArray(chart.items) ? (chart.items as Array<{ label?: unknown; value?: unknown }>) : []
    ).slice(0, 15);
    return {
      animation: false,
      color: colors,
      textStyle,
      tooltip: { ...tooltip, trigger: 'axis', axisPointer: { type: 'shadow' } },
      grid: { left: 12, right: 54, top: 18, bottom: 18, containLabel: true },
      xAxis: {
        type: 'value',
        axisLabel: { fontSize: 12, color: axisColor },
        splitLine: { lineStyle: { color: lineColor } },
      },
      yAxis: {
        type: 'category',
        inverse: true,
        data: items.map((item) => String(item.label ?? '')),
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { fontSize: 12, color: '#1e293b' },
      },
      series: [
        {
          type: 'bar',
          data: items.map((item, idx) => ({
            value: Number(item.value) || 0,
            itemStyle: { color: colors[idx % colors.length], borderRadius: [0, 5, 5, 0] },
          })),
          barMaxWidth: 24,
          label: { show: true, position: 'right', fontSize: 12, color: '#334155' },
        },
      ],
    };
  }

  if (view === 'pie') {
    const items = (
      Array.isArray(chart.items) ? (chart.items as Array<{ label?: unknown; value?: unknown }>) : []
    )
      .filter((item) => Number(item.value) > 0)
      .slice(0, 8);
    return {
      animation: false,
      color: colors,
      textStyle,
      tooltip: { ...tooltip, trigger: 'item', formatter: '{b}<br/>{c}（{d}%）' },
      legend: { ...legend, orient: 'vertical', right: 8, top: 'middle' },
      series: [
        {
          type: 'pie',
          radius: ['0%', '62%'],
          center: ['36%', '54%'],
          data: items.map((item) => ({
            name: String(item.label ?? ''),
            value: Number(item.value) || 0,
          })),
          label: { fontSize: 12, color: '#334155', formatter: '{b}\n{d}%' },
          itemStyle: { borderColor: '#ffffff', borderWidth: 2 },
        },
      ],
    };
  }

  if (view === 'heatmap') {
    const xLabels = Array.isArray(chart.x_labels) ? (chart.x_labels as string[]) : [];
    const yLabels = Array.isArray(chart.y_labels) ? (chart.y_labels as string[]) : [];
    const cells = Array.isArray(chart.cells)
      ? (chart.cells as Array<{ x: string; y: string; value: unknown }>)
      : [];
    const values = cells.map((c) => Number(c.value)).filter(Number.isFinite);
    const min = values.length ? Math.min(...values) : 0;
    const max = values.length ? Math.max(...values) : 1;
    const xIndex = new Map(xLabels.map((l, i) => [l, i]));
    const yIndex = new Map(yLabels.map((l, i) => [l, i]));
    return {
      animation: false,
      textStyle,
      tooltip: { ...tooltip, trigger: 'item' },
      grid: { left: 90, right: 32, top: 48, bottom: 70 },
      xAxis: {
        type: 'category',
        data: xLabels,
        splitArea: { show: true },
        axisLabel: { fontSize: 12, color: axisColor },
      },
      yAxis: {
        type: 'category',
        data: yLabels,
        splitArea: { show: true },
        axisLabel: { fontSize: 12, color: '#1e293b' },
      },
      visualMap: {
        min,
        max: min === max ? max + 1 : max,
        calculable: true,
        orient: 'horizontal',
        left: 'center',
        bottom: 6,
        inRange: { color: ['#f4f9fb', colors[1], colors[0]] },
      },
      series: [
        {
          type: 'heatmap',
          data: cells.map((c) => [xIndex.get(c.x) ?? 0, yIndex.get(c.y) ?? 0, Number(c.value)]),
          label: { show: true, fontSize: 12, color: '#1e293b' },
        },
      ],
    };
  }

  if (view === 'scatter') {
    const points = Array.isArray(chart.points) ? (chart.points as Array<[unknown, unknown]>) : [];
    return {
      animation: false,
      color: [colors[0]],
      textStyle,
      tooltip: { ...tooltip, trigger: 'item' },
      grid: { left: 72, right: 32, top: 42, bottom: 50 },
      xAxis: {
        type: 'value',
        name: String(chart.x_label || ''),
        axisLabel: { fontSize: 12, color: axisColor },
        splitLine: { lineStyle: { color: lineColor } },
      },
      yAxis: {
        type: 'value',
        name: String(chart.y_label || ''),
        axisLabel: { fontSize: 12, color: axisColor },
        splitLine: { lineStyle: { color: lineColor } },
      },
      series: [
        {
          type: 'scatter',
          symbolSize: 8,
          data: points.map((p) => [Number(p[0]), Number(p[1])]),
          itemStyle: { opacity: 0.86 },
        },
      ],
    };
  }

  if (view === 'mindmap') {
    const root = chart.root as TreeNode | undefined;
    return {
      animation: false,
      textStyle,
      tooltip: { ...tooltip, trigger: 'item' },
      series: [
        {
          type: 'tree',
          data: root ? [mapEchartsTree(root)] : [],
          left: '10%',
          right: '34%',
          top: '4%',
          bottom: '4%',
          orient: 'LR',
          symbol: 'circle',
          symbolSize: 8,
          initialTreeDepth: -1,
          expandAndCollapse: false,
          lineStyle: { color: colors[1], width: 1.6 },
          label: {
            position: 'left',
            align: 'right',
            verticalAlign: 'middle',
            distance: 8,
            fontSize: 13,
            color: '#1e293b',
          },
          leaves: {
            label: { position: 'right', align: 'left', fontSize: 13, color: '#475569' },
          },
        },
      ],
    };
  }

  return null;
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}

function serializeSvgElement(svg: SVGSVGElement): { markup: string; width: number; height: number } {
  const clone = svg.cloneNode(true) as SVGSVGElement;
  const width = Number(svg.getAttribute('width')) || svg.viewBox?.baseVal?.width || 880;
  const height = Number(svg.getAttribute('height')) || svg.viewBox?.baseVal?.height || 360;
  if (!clone.getAttribute('viewBox')) clone.setAttribute('viewBox', `0 0 ${width} ${height}`);
  clone.setAttribute('xmlns', SVG_NS);
  clone.setAttribute('width', String(width));
  clone.setAttribute('height', String(height));
  return { markup: new XMLSerializer().serializeToString(clone), width, height };
}

function exportChartSvg(container: HTMLElement | null, filename: string) {
  const svg = container?.querySelector('svg');
  if (!svg) return;
  const { markup } = serializeSvgElement(svg);
  downloadBlob(new Blob([markup], { type: 'image/svg+xml;charset=utf-8' }), `${safeChartName(filename)}.svg`);
}

function exportChartPng(container: HTMLElement | null, filename: string) {
  const svg = container?.querySelector('svg');
  if (!svg) return;
  const { markup, width, height } = serializeSvgElement(svg);
  const scale = 2;
  const blob = new Blob([markup], { type: 'image/svg+xml;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const img = new Image();
  img.onload = () => {
    const canvas = document.createElement('canvas');
    canvas.width = width * scale;
    canvas.height = height * scale;
    const ctx = canvas.getContext('2d');
    if (ctx) {
      ctx.fillStyle = '#ffffff';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
      canvas.toBlob((png) => {
        if (png) downloadBlob(png, `${safeChartName(filename)}.png`);
      }, 'image/png');
    }
    URL.revokeObjectURL(url);
  };
  img.onerror = () => URL.revokeObjectURL(url);
  img.src = url;
}

export interface CsvEchartsViewProps {
  task: TaskRecord;
  onPreviewArtifact: (artifact: Artifact) => void;
  renderSteps: () => React.ReactNode;
  renderArtifacts: () => React.ReactNode;
}

export const CsvEchartsView: React.FC<CsvEchartsViewProps> = ({
  task,
  onPreviewArtifact,
  renderSteps,
  renderArtifacts,
}) => {
  const summary = getTaskSummary(task);
  const datasets: CsvDatasetSummary[] = useMemo(() => {
    const raw = summary.datasets;
    if (Array.isArray(raw) && raw.length > 0) {
      return raw as CsvDatasetSummary[];
    }
    return [summary as CsvDatasetSummary];
  }, [summary]);

  const multi = datasets.length > 1;
  const palette = useMemo(() => resolvePalette(summary), [summary]);

  const [datasetIdx, setDatasetIdx] = useState(0);
  const safeDatasetIdx = Math.min(datasetIdx, Math.max(0, datasets.length - 1));
  const currentDataset = datasets[safeDatasetIdx] || datasets[0];

  const viewOptions: CsvViewOption[] = useMemo(() => {
    const raw =
      Array.isArray(currentDataset?.view_options) && currentDataset.view_options.length > 0
        ? currentDataset.view_options
        : [{ id: 'profile_bar', label: '列总览', enabled: true, reason: '' }];
    return raw.filter((item) => item.id !== 'wordcloud');
  }, [currentDataset]);

  const defaultView = useMemo(() => {
    const enabled = viewOptions.filter((v) => v.enabled);
    const rec = currentDataset?.recommended_view || 'profile_bar';
    if (enabled.some((v) => v.id === rec)) return rec;
    return enabled[0]?.id || 'profile_bar';
  }, [currentDataset, viewOptions]);

  const [activeView, setActiveView] = useState(defaultView);
  const [lightboxOpen, setLightboxOpen] = useState(false);
  const [zoom, setZoom] = useState(1.2);
  const [lightboxSvgMarkup, setLightboxSvgMarkup] = useState<string | null>(null);

  useEffect(() => {
    setDatasetIdx(0);
  }, [task.id]);

  useEffect(() => {
    setActiveView(defaultView);
  }, [defaultView, safeDatasetIdx, task.id]);

  const chartHostRef = useRef<HTMLDivElement | null>(null);
  const chartInstanceRef = useRef<echarts.ECharts | null>(null);

  const activeChartData = currentDataset?.charts?.[activeView] || null;
  const activeViewLabel = viewOptions.find((v) => v.id === activeView)?.label || activeView;
  const chartFilename = `${targetLabel(task)}-${currentDataset?.name || 'data'}-${activeViewLabel}`;

  const chartHeight = useMemo(() => {
    if (!activeChartData) return 320;
    if (activeView === 'bar' || activeView === 'profile_bar') {
      const len = Array.isArray(activeChartData.items) ? activeChartData.items.length : 0;
      return Math.max(200, Math.min(430, 76 + len * 40));
    }
    if (activeView === 'mindmap') {
      const root = activeChartData.root as TreeNode | undefined;
      return Math.max(400, 90 + (root?.children?.length || 0) * 80);
    }
    return 360;
  }, [activeChartData, activeView]);

  useEffect(() => {
    const host = chartHostRef.current;
    if (!host || !activeChartData) {
      if (chartInstanceRef.current) {
        chartInstanceRef.current.dispose();
        chartInstanceRef.current = null;
      }
      return;
    }

    const option = buildCsvEchartsOption(activeView, activeChartData, palette);
    if (!option) return;

    if (chartInstanceRef.current) {
      chartInstanceRef.current.dispose();
      chartInstanceRef.current = null;
    }

    const width = Math.max(620, host.clientWidth || 760);
    const instance = echarts.init(host, null, { renderer: 'svg', width, height: chartHeight });
    instance.setOption(option, true);
    chartInstanceRef.current = instance;

    const observer = new ResizeObserver((entries) => {
      const nextWidth = Math.round(entries[0]?.contentRect.width || 0);
      if (nextWidth > 0 && chartInstanceRef.current) {
        chartInstanceRef.current.resize({ width: nextWidth, height: chartHeight });
      }
    });
    observer.observe(host);

    return () => {
      observer.disconnect();
      instance.dispose();
      if (chartInstanceRef.current === instance) {
        chartInstanceRef.current = null;
      }
    };
  }, [activeView, activeChartData, palette, chartHeight]);

  useEffect(() => {
    if (!lightboxOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        setLightboxOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [lightboxOpen]);

  const openLightbox = () => {
    const svg = chartHostRef.current?.querySelector('svg');
    if (svg) {
      setLightboxSvgMarkup(serializeSvgElement(svg).markup);
    } else {
      setLightboxSvgMarkup(null);
    }
    setZoom(1.2);
    setLightboxOpen(true);
  };

  const rawCompleteness = currentDataset?.completeness ?? summary.completeness;
  const completenessNum = rawCompleteness === undefined || rawCompleteness === null ? 100 : Number(rawCompleteness);
  const completenessPct = Number.isFinite(completenessNum)
    ? Math.max(0, Math.min(100, Math.round(completenessNum)))
    : 100;
  const recommendedOption = viewOptions.find((v) => v.id === currentDataset?.recommended_view);

  const columnRolesEntries: Array<{ name: string; role: string }> = useMemo(() => {
    const raw = currentDataset?.column_roles ?? summary.column_roles;
    if (Array.isArray(raw)) {
      return (raw as CsvColumnRole[])
        .filter((c) => c.name)
        .map((c) => ({ name: String(c.name), role: String(c.role || c.type || '-') }));
    }
    if (raw && typeof raw === 'object') {
      return Object.entries(raw as Record<string, string>).map(([name, role]) => ({
        name,
        role: String(role),
      }));
    }
    return [];
  }, [currentDataset, summary]);

  const reportArtifact = task.artifacts.find((a) => a.filename.endsWith('.md'));

  return (
    <div className="tp-workspace-grid" data-testid="csv-echarts-view">
      <div className="tp-workspace-main">
        {/* Profile / Completeness / Column Roles Summary */}
        <section className="tp-card">
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span className="tp-batch-chip">
                {CSV_TABLE_KINDS[String(summary.table_kind || '')] || '混合表'}
              </span>
              <strong>{String(summary.message || 'CSV 分析完成')}</strong>
            </div>
            {reportArtifact && (
              <button
                type="button"
                className="tp-btn small"
                onClick={() => onPreviewArtifact(reportArtifact)}
              >
                查看分析报告
              </button>
            )}
          </div>

          <div className="tp-csv-stats">
            <div className="tp-csv-stat">
              <small>数据规模</small>
              <strong>
                {multi
                  ? `${datasets.length} 文件 · ${String(summary.rows ?? 0)} 行`
                  : `${String(summary.rows ?? 0)} 行 × ${String(summary.columns ?? 0)} 列`}
              </strong>
            </div>
            <div className="tp-csv-stat">
              <small>完整度</small>
              <strong>{completenessPct}%</strong>
            </div>
            <div className="tp-csv-stat">
              <small>重复行</small>
              <strong>{String(currentDataset?.duplicate_rows ?? summary.duplicate_rows ?? 0)}</strong>
            </div>
            <div className="tp-csv-stat">
              <small>推荐视图</small>
              <strong>{multi ? '按数据集切换' : recommendedOption?.label || '列总览'}</strong>
            </div>
          </div>

          {!multi && recommendedOption?.reason && (
            <p className="tp-note">为什么推荐：{recommendedOption.reason}</p>
          )}
          {Boolean(currentDataset?.insight || summary.insight) && (
            <p className="tp-conclusion">{String(currentDataset?.insight || summary.insight)}</p>
          )}

          {columnRolesEntries.length > 0 && (
            <div style={{ marginTop: 10, display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
              <span className="tp-filter-label">列角色：</span>
              {columnRolesEntries.slice(0, 12).map((col) => (
                <span key={col.name} className="tp-tag-chip">
                  {col.name}: {col.role}
                </span>
              ))}
            </div>
          )}
        </section>

        {/* Chart Card */}
        <section className="tp-card">
          <div className="tp-csv-chart-header">
            <h3 style={{ margin: 0 }}>交互式图表</h3>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              <button type="button" className="tp-btn small" onClick={openLightbox} disabled={!activeChartData}>
                放大预览
              </button>
              <button
                type="button"
                className="tp-btn small"
                onClick={() => exportChartSvg(chartHostRef.current, chartFilename)}
                disabled={!activeChartData}
              >
                下载 SVG
              </button>
              <button
                type="button"
                className="tp-btn small"
                onClick={() => exportChartPng(chartHostRef.current, chartFilename)}
                disabled={!activeChartData}
              >
                下载 PNG
              </button>
            </div>
          </div>

          {multi && (
            <div className="tp-csv-tabs" role="tablist" aria-label="切换数据集">
              {datasets.map((ds, idx) => (
                <button
                  key={ds.name || idx}
                  type="button"
                  role="tab"
                  aria-selected={idx === safeDatasetIdx}
                  className={`tp-detail-tab ${idx === safeDatasetIdx ? 'is-active' : ''}`}
                  onClick={() => setDatasetIdx(idx)}
                >
                  {ds.name || `数据集 ${idx + 1}`}
                </button>
              ))}
            </div>
          )}

          <div className="tp-csv-tabs" role="tablist" aria-label="切换图表视图">
            {viewOptions.map((opt) => (
              <button
                key={opt.id}
                type="button"
                role="tab"
                aria-selected={opt.id === activeView}
                disabled={!opt.enabled}
                title={!opt.enabled ? opt.reason || '当前表格不适合该视图' : undefined}
                className={`tp-detail-tab ${opt.id === activeView ? 'is-active' : ''}`}
                onClick={() => setActiveView(opt.id)}
              >
                {opt.label}
              </button>
            ))}
          </div>

          {activeChartData ? (
            <div
              className="tp-csv-canvas"
              data-testid="csv-chart-container"
              style={{ height: chartHeight }}
              onClick={openLightbox}
              title="点击放大预览图表"
            >
              <div ref={chartHostRef} style={{ width: '100%', height: '100%' }} />
            </div>
          ) : (
            <p className="tp-note">当前视图没有可用的图表数据。</p>
          )}
        </section>

        {task.artifacts.length > 0 && (
          <details className="tp-card">
            <summary style={{ cursor: 'pointer', fontWeight: 600 }}>
              任务产物（{task.artifacts.length}）
            </summary>
            <div style={{ marginTop: 10 }}>{renderArtifacts()}</div>
          </details>
        )}

        {task.steps.length > 0 && (
          <details className="tp-card">
            <summary style={{ cursor: 'pointer', fontWeight: 600 }}>
              执行步骤（{task.steps.length}）
            </summary>
            <div style={{ marginTop: 10 }}>{renderSteps()}</div>
          </details>
        )}
      </div>

      <aside className="tp-workspace-side">
        <TaskChatPanel
          task={task}
          title="就这份数据继续提问"
          placeholder="例如：这列数值说明了什么趋势？"
        />
      </aside>

      {/* Zoom Lightbox Modal */}
      {lightboxOpen && (
        <div
          className="tp-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="图表放大预览"
          onClick={(e) => {
            if (e.target === e.currentTarget) setLightboxOpen(false);
          }}
        >
          <div className="tp-modal is-wide">
            <header className="tp-modal-head">
              <div>
                <p className="tp-detail-eyebrow">图表预览</p>
                <h3>
                  {currentDataset?.name || '数据集'} · {activeViewLabel}
                </h3>
              </div>
              <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                <button
                  type="button"
                  className="tp-btn small"
                  onClick={() => setZoom((z) => Math.max(0.5, Number((z - 0.2).toFixed(1))))}
                >
                  −
                </button>
                <span className="tp-field-hint">{Math.round(zoom * 100)}%</span>
                <button
                  type="button"
                  className="tp-btn small"
                  onClick={() => setZoom((z) => Math.min(3, Number((z + 0.2).toFixed(1))))}
                >
                  ＋
                </button>
                <button type="button" className="tp-btn small" onClick={() => setZoom(1)}>
                  复位
                </button>
                <button
                  type="button"
                  className="tp-btn small"
                  onClick={() => exportChartSvg(chartHostRef.current, chartFilename)}
                >
                  下载 SVG
                </button>
                <button
                  type="button"
                  className="tp-btn small"
                  onClick={() => exportChartPng(chartHostRef.current, chartFilename)}
                >
                  下载 PNG
                </button>
                <button
                  type="button"
                  className="tp-icon-btn"
                  aria-label="关闭预览"
                  onClick={() => setLightboxOpen(false)}
                >
                  ×
                </button>
              </div>
            </header>
            <div className="tp-modal-body">
              <div className="tp-lightbox-stage">
                {lightboxSvgMarkup ? (
                  <div
                    style={{ width: `${Math.round(zoom * 100)}%`, maxWidth: 'none' }}
                    dangerouslySetInnerHTML={{ __html: lightboxSvgMarkup }}
                  />
                ) : (
                  <p className="tp-note">当前图表无可放大图像。</p>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
