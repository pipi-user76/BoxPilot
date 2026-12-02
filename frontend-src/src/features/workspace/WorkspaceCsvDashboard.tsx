import { useEffect, useMemo, useRef, useState } from 'react';
import * as echarts from 'echarts';
import { CSV_TABLE_KINDS } from '../tasks/constants';
import { buildCsvEchartsOption } from '../tasks/CsvEchartsView';

const DEFAULT_PALETTE = ['#466F87', '#78B6C8', '#F2D98E', '#E48578', '#98AF1E'];
const SVG_NS = 'http://www.w3.org/2000/svg';

interface CsvViewOption {
  id: string;
  label: string;
  enabled: boolean;
  reason?: string;
}

interface CsvDataset {
  name?: string;
  rows?: number;
  columns?: number;
  completeness?: number;
  duplicate_rows?: number;
  table_kind?: string;
  recommended_view?: string;
  view_options?: CsvViewOption[];
  charts?: Record<string, Record<string, unknown>>;
  profile?: { columns?: Array<{ name?: string; role?: string }> };
  column_summary?: Array<{ name?: string; role?: string; type?: string }>;
  insight?: string;
}

export function parseCsvSummaryJson(raw: string): Record<string, unknown> | null {
  if (!raw.trim()) return null;
  try {
    const data = JSON.parse(raw) as unknown;
    if (!data || typeof data !== 'object' || Array.isArray(data)) return null;
    const obj = data as Record<string, unknown>;
    const hasDatasets = Array.isArray(obj.datasets) && obj.datasets.length > 0;
    const hasCharts = Boolean(obj.charts && typeof obj.charts === 'object');
    if (!hasDatasets && !hasCharts) return null;
    return obj;
  } catch {
    return null;
  }
}

function resolvePalette(summary: Record<string, unknown>): string[] {
  const raw = Array.isArray(summary.palette) ? summary.palette : [];
  return DEFAULT_PALETTE.map((fallback, idx) =>
    /^#[0-9a-f]{6}$/i.test(String(raw[idx] || '')) ? String(raw[idx]) : fallback,
  );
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

function serializeSvg(svg: SVGSVGElement): { markup: string; width: number; height: number } {
  const clone = svg.cloneNode(true) as SVGSVGElement;
  const width = Number(svg.getAttribute('width')) || svg.viewBox?.baseVal?.width || 760;
  const height = Number(svg.getAttribute('height')) || svg.viewBox?.baseVal?.height || 340;
  if (!clone.getAttribute('viewBox')) clone.setAttribute('viewBox', `0 0 ${width} ${height}`);
  clone.setAttribute('xmlns', SVG_NS);
  clone.setAttribute('width', String(width));
  clone.setAttribute('height', String(height));
  return { markup: new XMLSerializer().serializeToString(clone), width, height };
}

function exportSvg(host: HTMLElement | null, name: string) {
  const svg = host?.querySelector('svg');
  if (!svg) return;
  const { markup } = serializeSvg(svg);
  downloadBlob(new Blob([markup], { type: 'image/svg+xml;charset=utf-8' }), `${name}.svg`);
}

function exportPng(host: HTMLElement | null, name: string) {
  const svg = host?.querySelector('svg');
  if (!svg) return;
  const { markup, width, height } = serializeSvg(svg);
  const scale = 2;
  const url = URL.createObjectURL(new Blob([markup], { type: 'image/svg+xml;charset=utf-8' }));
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
        if (png) downloadBlob(png, `${name}.png`);
      }, 'image/png');
    }
    URL.revokeObjectURL(url);
  };
  img.onerror = () => URL.revokeObjectURL(url);
  img.src = url;
}

export function WorkspaceCsvDashboard({ summaryJson }: { summaryJson: string }) {
  const summary = useMemo(() => parseCsvSummaryJson(summaryJson), [summaryJson]);
  const [datasetIdx, setDatasetIdx] = useState(0);
  const [showRaw, setShowRaw] = useState(false);

  const datasets: CsvDataset[] = useMemo(() => {
    if (!summary) return [];
    if (Array.isArray(summary.datasets) && summary.datasets.length > 0) {
      return summary.datasets as CsvDataset[];
    }
    return [summary as CsvDataset];
  }, [summary]);

  const safeIdx = Math.min(datasetIdx, Math.max(0, datasets.length - 1));
  const current = datasets[safeIdx] || datasets[0];
  const palette = useMemo(() => (summary ? resolvePalette(summary) : DEFAULT_PALETTE), [summary]);

  const viewOptions: CsvViewOption[] = useMemo(() => {
    const raw =
      Array.isArray(current?.view_options) && current.view_options.length > 0
        ? current.view_options
        : Object.keys(current?.charts || {}).map((id) => ({ id, label: id, enabled: true }));
    return raw.filter((v) => v.id !== 'wordcloud');
  }, [current]);

  const defaultView = useMemo(() => {
    const enabled = viewOptions.filter((v) => v.enabled);
    const rec = current?.recommended_view || 'profile_bar';
    if (enabled.some((v) => v.id === rec)) return rec;
    return enabled[0]?.id || 'profile_bar';
  }, [current, viewOptions]);

  const [activeView, setActiveView] = useState(defaultView);
  useEffect(() => {
    setActiveView(defaultView);
  }, [defaultView, safeIdx]);

  const hostRef = useRef<HTMLDivElement>(null);
  const activeChart = current?.charts?.[activeView] || null;
  const chartHeight = useMemo(() => {
    if (!activeChart) return 300;
    if (activeView === 'bar' || activeView === 'profile_bar') {
      const len = Array.isArray(activeChart.items) ? activeChart.items.length : 0;
      return Math.max(220, Math.min(420, 76 + len * 36));
    }
    if (activeView === 'mindmap') return 380;
    return 330;
  }, [activeChart, activeView]);

  useEffect(() => {
    const host = hostRef.current;
    if (!host || !activeChart || showRaw) return;
    const option = buildCsvEchartsOption(activeView, activeChart, palette);
    if (!option) return;
    const width = Math.max(300, host.clientWidth || 540);
    const instance = echarts.init(host, null, { renderer: 'svg', width, height: chartHeight });
    instance.setOption(option, true);
    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined') {
      observer = new ResizeObserver((entries) => {
        const nextW = Math.round(entries[0]?.contentRect.width || 0);
        if (nextW > 0) instance.resize({ width: nextW, height: chartHeight });
      });
      observer.observe(host);
    }
    return () => {
      observer?.disconnect();
      instance.dispose();
    };
  }, [activeView, activeChart, palette, chartHeight, showRaw]);

  if (!summary || !current) return null;

  const completenessRaw = current.completeness ?? (summary.completeness as number | undefined) ?? 100;
  const completenessPct =
    completenessRaw <= 1 && completenessRaw > 0
      ? Math.round(completenessRaw * 100)
      : Math.round(Number(completenessRaw) || 0);
  const tableKind = CSV_TABLE_KINDS[String(current.table_kind || summary.table_kind || '')] || '混合表';
  const activeLabel = viewOptions.find((v) => v.id === activeView)?.label || activeView;
  const exportName = `${(current.name || 'csv').replace(/\.csv$/i, '')}-${activeView}`;
  const roles = (current.profile?.columns || current.column_summary || []).filter((c) => c?.name).slice(0, 12);

  return (
    <div className="ws-csv-dashboard" data-testid="workspace-csv-dashboard">
      <div className="ws-csv-metrics">
        <div className="ws-csv-metric">
          <small>数据规模</small>
          <strong>
            {String(current.rows ?? summary.rows ?? 0)} 行 × {String(current.columns ?? summary.columns ?? 0)} 列
          </strong>
        </div>
        <div className="ws-csv-metric">
          <small>完整度</small>
          <strong>{completenessPct}%</strong>
        </div>
        <div className="ws-csv-metric">
          <small>重复行</small>
          <strong>{String(current.duplicate_rows ?? summary.duplicate_rows ?? 0)}</strong>
        </div>
        <div className="ws-csv-metric">
          <small>表型</small>
          <strong>{tableKind}</strong>
        </div>
      </div>

      {datasets.length > 1 && (
        <div className="ws-csv-tabs" role="tablist" aria-label="切换数据集">
          {datasets.map((ds, idx) => (
            <button
              key={ds.name || idx}
              type="button"
              role="tab"
              aria-selected={safeIdx === idx}
              className={safeIdx === idx ? 'is-active' : ''}
              onClick={() => setDatasetIdx(idx)}
            >
              {ds.name || `数据集 ${idx + 1}`}
            </button>
          ))}
        </div>
      )}

      <div className="ws-csv-toolbar">
        <div className="ws-csv-tabs" role="tablist" aria-label="切换图表视图">
          {viewOptions.map((opt) => (
            <button
              key={opt.id}
              type="button"
              role="tab"
              aria-selected={!showRaw && activeView === opt.id}
              className={!showRaw && activeView === opt.id ? 'is-active' : ''}
              disabled={!opt.enabled}
              title={opt.enabled ? opt.label : opt.reason || '当前数据不适用此视图'}
              onClick={() => {
                setShowRaw(false);
                setActiveView(opt.id);
              }}
            >
              {opt.label}
              {opt.id === current.recommended_view ? ' ★' : ''}
            </button>
          ))}
        </div>
        <div className="ws-csv-export-actions">
          {!showRaw && activeChart && (
            <>
              <button type="button" onClick={() => exportSvg(hostRef.current, exportName)}>
                SVG
              </button>
              <button type="button" onClick={() => exportPng(hostRef.current, exportName)}>
                PNG
              </button>
            </>
          )}
          <button type="button" onClick={() => setShowRaw((v) => !v)}>
            {showRaw ? '返回图表' : '原始 JSON'}
          </button>
        </div>
      </div>

      {showRaw ? (
        <pre className="artifact-pre">{summaryJson}</pre>
      ) : activeChart ? (
        <div className="ws-csv-chart-box">
          <div className="ws-csv-chart-title">
            <strong>{String(activeChart.title || activeLabel)}</strong>
          </div>
          <div ref={hostRef} style={{ width: '100%', height: chartHeight }} />
        </div>
      ) : (
        <p className="artifact-truncated-note">当前视图无可渲染图表数据。</p>
      )}

      {Boolean(current.insight || summary.insight) && (
        <p className="ws-csv-insight">{String(current.insight || summary.insight)}</p>
      )}

      {roles.length > 0 && (
        <div className="ws-csv-roles">
          {roles.map((col, idx) => (
            <span key={`${col.name}-${idx}`} className="ws-csv-role-chip">
              {col.name}: {col.role || '-'}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
