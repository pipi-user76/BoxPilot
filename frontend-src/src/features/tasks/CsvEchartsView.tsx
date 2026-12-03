import type * as echarts from 'echarts';

interface TreeNode {
  name?: string;
  value?: string | number;
  children?: TreeNode[];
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
