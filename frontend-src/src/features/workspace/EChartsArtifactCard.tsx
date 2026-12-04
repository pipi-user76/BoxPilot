import React, { useEffect, useRef, useState } from 'react';
import * as echarts from 'echarts';
import { parseSafeChart } from './chartSafety';

export interface EChartsArtifactCardProps {
  title: string;
  jsonContent: string;
}

export const EChartsArtifactCard: React.FC<EChartsArtifactCardProps> = ({ title, jsonContent }) => {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const [parseError, setParseError] = useState<string | null>(null);
  const trimmed = (jsonContent || '').trim();

  useEffect(() => {
    const el = hostRef.current;
    if (!el || !trimmed) return;
    let option: Record<string, unknown>;
    try {
      option = parseSafeChart(trimmed);
      setParseError(null);
    } catch (err) {
      setParseError(err instanceof Error ? err.message : 'ECharts JSON 解析失败');
      return;
    }

    const chart = echarts.init(el);
    try {
      chart.setOption(option as echarts.EChartsOption);
    } catch (err) {
      setParseError(err instanceof Error ? err.message : '图表渲染失败');
    }

    let raf = 0;
    const onResize = () => {
      if (raf) cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => chart.resize());
    };
    onResize();
    window.addEventListener('resize', onResize);
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(onResize) : null;
    ro?.observe(el);

    return () => {
      if (raf) cancelAnimationFrame(raf);
      window.removeEventListener('resize', onResize);
      ro?.disconnect();
      chart.dispose();
    };
  }, [trimmed]);

  if (!trimmed) {
    return (
      <div className="ws-chart-card">
        {title && <div className="ws-chart-title">{title}</div>}
        <div className="ws-chart-loading">正在加载图表数据…</div>
      </div>
    );
  }

  return (
    <div className="ws-chart-card">
      {title && <div className="ws-chart-title">{title}</div>}
      {parseError && <div className="ws-error-box">图表异常：{parseError}</div>}
      <div
        ref={hostRef}
        className="ws-chart-canvas"
        style={{ width: '100%', minHeight: 340 }}
        hidden={!!parseError}
      />
    </div>
  );
};
