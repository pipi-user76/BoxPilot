const TOP_KEYS = new Set(['title', 'legend', 'tooltip', 'grid', 'xAxis', 'yAxis', 'series', 'dataset', 'color', 'backgroundColor', 'textStyle', 'animation', 'dataZoom', 'visualMap']);
const TYPES = new Set(['line', 'bar', 'pie', 'scatter', 'heatmap', 'radar']);
const UNSAFE_KEYS = new Set(['__proto__', 'prototype', 'constructor', 'formatter', 'renderItem', 'onclick', 'link', 'sublink', 'image', 'symbol', 'rich', 'graphic', 'toolbox']);

export function parseSafeChart(source: string): Record<string, unknown> {
  if (source.length > 1000000) throw new Error('图表配置过大');
  const option: unknown = JSON.parse(source);
  if (!option || Array.isArray(option) || typeof option !== 'object') throw new Error('图表配置必须是对象');
  for (const key of Object.keys(option)) if (!TOP_KEYS.has(key)) throw new Error(`不支持的图表选项：${key}`);
  let count = 0;
  function walk(value: unknown, depth: number) {
    if (++count > 50000 || depth > 15) throw new Error('图表配置过于复杂');
    if (typeof value === 'string' && (value.length > 10000 || /<|javascript:|data:|image:\/\//i.test(value))) throw new Error('图表含不安全文本');
    if (value && typeof value === 'object') for (const [key, child] of Object.entries(value)) {
      if (UNSAFE_KEYS.has(key) || key.toLowerCase().startsWith('on')) throw new Error(`不支持的图表选项：${key}`);
      walk(child, depth + 1);
    }
  }
  walk(option, 0);
  const result = option as Record<string, unknown>;
  if (!Array.isArray(result.series) || result.series.length > 20 || !result.series.every(s => s && TYPES.has(s.type))) throw new Error('不支持的图表类型');
  // Canvas prevents user data from becoming HTML in tooltip overlays.
  result.tooltip = { trigger: 'item', renderMode: 'richText', confine: true };
  return result;
}
