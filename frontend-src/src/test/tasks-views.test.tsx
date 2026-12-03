import { describe, expect, it } from 'vitest';
import { buildCsvEchartsOption } from '../features/tasks/CsvEchartsView';

describe('buildCsvEchartsOption', () => {
  it('builds ECharts options for pie, heatmap, scatter, and mindmap chart types', () => {
    const colors = ['#466F87', '#78B6C8', '#F2D98E', '#E48578', '#98AF1E'];

    const pieOpt = buildCsvEchartsOption(
      'pie',
      { items: [{ label: 'East', value: 60 }, { label: 'West', value: 40 }] },
      colors,
    );
    expect(pieOpt?.series).toEqual(
      expect.arrayContaining([expect.objectContaining({ type: 'pie' })]),
    );

    const heatmapOpt = buildCsvEchartsOption(
      'heatmap',
      {
        x_labels: ['Jan', 'Feb'],
        y_labels: ['A', 'B'],
        cells: [
          { x: 'Jan', y: 'A', value: 10 },
          { x: 'Feb', y: 'B', value: 25 },
        ],
      },
      colors,
    );
    expect(heatmapOpt?.series).toEqual(
      expect.arrayContaining([expect.objectContaining({ type: 'heatmap' })]),
    );
    expect(heatmapOpt?.visualMap).toBeDefined();

    const scatterOpt = buildCsvEchartsOption(
      'scatter',
      { x_label: 'Age', y_label: 'Score', points: [[20, 88], [30, 95]] },
      colors,
    );
    expect(scatterOpt?.series).toEqual(
      expect.arrayContaining([expect.objectContaining({ type: 'scatter' })]),
    );

    const mindmapOpt = buildCsvEchartsOption(
      'mindmap',
      { root: { name: 'Root', children: [{ name: 'Col1', value: '100%' }] } },
      colors,
    );
    expect(mindmapOpt?.series).toEqual(
      expect.arrayContaining([expect.objectContaining({ type: 'tree' })]),
    );
  });
});
