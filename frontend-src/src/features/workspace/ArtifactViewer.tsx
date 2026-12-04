import { useMemo, useState } from 'react';
import { workspaceApi } from '../../api';
import { MarkdownContent } from '../../components/MarkdownContent';
import type { AgentArtifactRecord } from '../../types';
import { EChartsArtifactCard } from './EChartsArtifactCard';
import { KnowledgePanel } from './KnowledgePanel';
import { parseCsvSummaryJson, WorkspaceCsvDashboard } from './WorkspaceCsvDashboard';
import { parseAcceptanceJson, WorkspaceInspectionSummary } from './WorkspaceInspectionSummary';
import { copyTextToClipboard } from '../../utils/browser';

export type ArtifactGroupKey = 'report' | 'chart' | 'data' | 'other';
export type ArtifactTier = 'primary' | 'process';

function isCsvSummaryFile(filename: string): boolean {
  const lower = filename.toLowerCase();
  return lower === 'summary.json' || lower.endsWith('-summary.json');
}

function isAcceptanceFile(filename: string): boolean {
  const lower = filename.toLowerCase();
  return lower === 'acceptance.json' || lower.endsWith('-acceptance.json');
}

export function artifactGroup(art: AgentArtifactRecord): ArtifactGroupKey {
  if (art.kind === 'markdown' || art.filename.endsWith('.md') || isAcceptanceFile(art.filename)) {
    return 'report';
  }
  if (
    art.kind === 'echarts' ||
    art.kind === 'image' ||
    art.filename.endsWith('.echarts.json') ||
    isCsvSummaryFile(art.filename)
  ) {
    return 'chart';
  }
  if (art.kind === 'csv' || art.filename.endsWith('.csv') || art.filename.endsWith('.json')) return 'data';
  return 'other';
}

export function artifactTier(art: AgentArtifactRecord): ArtifactTier {
  const group = artifactGroup(art);
  return group === 'report' || group === 'chart' ? 'primary' : 'process';
}

const EN_TOKEN_ZH: Record<string, string> = {
  store: '门店',
  stores: '门店',
  shop: '门店',
  category: '品类',
  categories: '品类',
  product: '商品',
  products: '商品',
  item: '商品',
  items: '商品',
  sales: '销售',
  sale: '销售',
  revenue: '营收',
  amount: '金额',
  profit: '利润',
  price: '价格',
  order: '订单',
  orders: '订单',
  member: '会员',
  payment: '支付方式',
  pay: '支付',
  daily: '每日',
  weekly: '每周',
  monthly: '月度',
  date: '日期',
  time: '时间',
  trend: '趋势',
  summary: '汇总',
  total: '总计',
  stats: '统计',
  stat: '统计',
  analysis: '分析',
  report: '报告',
  detail: '明细',
  details: '明细',
  anomaly: '异常',
  anomalies: '异常',
  outlier: '异常值',
  outliers: '异常值',
  duplicate: '重复',
  duplicates: '重复',
  missing: '缺失',
  top: '排行',
  rank: '排名',
  ranking: '排名',
  compare: '对比',
  comparison: '对比',
  chart: '图表',
  bar: '柱状图',
  line: '折线图',
  pie: '饼图',
  heatmap: '热力图',
  scatter: '散点图',
  region: '区域',
  city: '城市',
  channel: '渠道',
  user: '用户',
  users: '用户',
  customer: '客户',
  discount: '折扣',
  quantity: '数量',
  qty: '数量',
  result: '结果',
  output: '输出',
  data: '数据',
  clean: '清洗',
  cleaned: '清洗',
  check: '检查',
  test: '测试',
  install: '依赖安装',
  repo: '仓库',
  wiki: '架构导读',
};

function humanizeEnglishStem(stem: string, kind: string): string {
  if (/[\u4e00-\u9fff]/.test(stem)) return stem;
  const parts = stem
    .replace(/([a-z])([A-Z])/g, '$1_$2')
    .toLowerCase()
    .split(/[-_\s]+/)
    .filter(Boolean);
  if (!parts.length) return stem;
  let matched = 0;
  const translated = parts.map((p) => {
    if (EN_TOKEN_ZH[p]) {
      matched += 1;
      return EN_TOKEN_ZH[p];
    }
    return p;
  });
  if (matched === 0) return stem;
  const joined = translated.join('');
  if (kind === 'csv' && !/[表细总计]/.test(joined)) return `${joined}汇总表`;
  if (kind === 'markdown' && !/[报告总结读]/.test(joined)) return `${joined}报告`;
  return joined;
}

export function artifactDisplayTitle(art: AgentArtifactRecord): string {
  const lower = art.filename.toLowerCase();
  if (isCsvSummaryFile(lower)) return '交互式图表看板';
  if (isAcceptanceFile(lower)) return '网页验收结论';
  if (lower === 'check-report.json') return '体检结构化数据';
  if (lower === 'compare.json') return '对比结构化数据';
  if (lower === 'fields.json') return '结构化提取数据';
  if (lower === 'repo-map.json') return '仓库结构索引';
  if (lower === 'test.log') return '测试运行日志';
  if (lower === 'install.log') return '依赖安装日志';
  if (lower.endsWith('.echarts.json')) {
    const stem = art.filename.replace(/\.echarts\.json$/i, '');
    const viewLabels: Record<string, string> = {
      line: '折线图',
      bar: '柱状图',
      pie: '占比饼图',
      heatmap: '热力图',
      scatter: '散点图',
      profile: '列总览图',
      trend: '趋势图',
    };
    const match = stem.match(/^(.+)-(line|bar|pie|heatmap|scatter|profile|trend)$/i);
    if (match) {
      return `${viewLabels[match[2].toLowerCase()] || '图表'} · ${humanizeEnglishStem(match[1], 'echarts')}`;
    }
    return humanizeEnglishStem(stem, 'echarts');
  }
  const base = art.filename.replace(/\.(md|echarts\.json|json|csv|png|jpg|jpeg|webp|txt|log)$/i, '');
  const map: Record<string, string> = {
    report: '分析报告',
    digest: '网页导读',
    reading: '精选导读',
    compare: '对比报告',
    'research-report': '研究报告',
    'check-report': '仓库体检报告',
    'inspection-report': '网页验收报告',
    'repo-wiki': '架构导读 Wiki',
    summary: '数据画像汇总',
    page: '桌面端截图',
    mobile: '移动端截图',
    screenshot: '网页截图',
    issues: '问题清单表',
    fields: '结构化字段表',
    items: '提取条目表',
  };
  const tagged = base.match(/^(.+?)--(.+)$/);
  if (tagged) {
    const leftKey = tagged[1].toLowerCase();
    const rightLabel = tagged[2].replace(/--+/g, ' · ').replace(/_/g, ' ').trim();
    const leftLabel = map[leftKey] || humanizeEnglishStem(tagged[1], art.kind);
    return rightLabel ? `${leftLabel} · ${rightLabel}` : leftLabel;
  }
  const legacyPrefixed = base.match(/^([0-9a-f]{8})-(.+)$/i);
  if (legacyPrefixed && map[legacyPrefixed[2].toLowerCase()]) {
    return `${map[legacyPrefixed[2].toLowerCase()]} · #${legacyPrefixed[1]}`;
  }
  return map[base.toLowerCase()] || humanizeEnglishStem(base, art.kind) || art.filename;
}

export function artifactKindTag(art: AgentArtifactRecord): string {
  if (isCsvSummaryFile(art.filename)) return '多视图看板';
  if (isAcceptanceFile(art.filename)) return '验收结论';
  if (art.kind === 'markdown') return '报告';
  if (art.kind === 'echarts') return '交互图表';
  if (art.kind === 'image') return '截图';
  if (art.kind === 'csv') return '表格';
  return '文件';
}

export function formatBytes(size: number): string {
  if (!Number.isFinite(size) || size <= 0) return '';
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

function parseCsvRows(text: string, maxRows = 80): { headers: string[]; rows: string[][]; more: boolean } {
  const lines = text.split(/\r?\n/).filter((line) => line.trim().length > 0);
  if (!lines.length) return { headers: [], rows: [], more: false };
  const parseLine = (line: string): string[] => {
    const out: string[] = [];
    let cur = '';
    let inQuotes = false;
    for (let i = 0; i < line.length; i += 1) {
      const ch = line[i];
      if (ch === '"') {
        if (inQuotes && line[i + 1] === '"') {
          cur += '"';
          i += 1;
        } else {
          inQuotes = !inQuotes;
        }
      } else if (ch === ',' && !inQuotes) {
        out.push(cur.trim());
        cur = '';
      } else {
        cur += ch;
      }
    }
    out.push(cur.trim());
    return out;
  };
  const headers = parseLine(lines[0]);
  const body = lines.slice(1, maxRows + 1).map(parseLine);
  return { headers, rows: body, more: lines.length > maxRows + 1 };
}

export function ArtifactViewer({
  workspaceId,
  artifact,
  content,
  truncated,
  floating,
  onToggleFloating,
  onTogglePin,
  onClose,
}: {
  workspaceId: string;
  artifact: AgentArtifactRecord;
  content: string;
  truncated?: boolean;
  floating?: boolean;
  onToggleFloating?: () => void;
  onTogglePin?: (artifact: AgentArtifactRecord) => void;
  onClose: () => void;
}) {
  const [copied, setCopied] = useState(false);
  const [archiveOpen, setArchiveOpen] = useState(false);
  const canArchive = ['markdown', 'csv'].includes(artifact.kind);
  const displayTitle = artifactDisplayTitle(artifact);
  const csv = useMemo(
    () => (artifact.kind === 'csv' && content ? parseCsvRows(content) : null),
    [artifact.kind, content],
  );
  const csvDashboardReady = useMemo(
    () => isCsvSummaryFile(artifact.filename) && Boolean(parseCsvSummaryJson(content)),
    [artifact.filename, content],
  );
  const acceptanceReady = useMemo(
    () => isAcceptanceFile(artifact.filename) && Boolean(parseAcceptanceJson(content)),
    [artifact.filename, content],
  );
  const downloadUrl = workspaceApi.artifactDownloadUrl(workspaceId, artifact.id, artifact.sha256);
  const inlineUrl = workspaceApi.artifactInlineUrl(workspaceId, artifact.id, artifact.sha256);

  return (
    <section className="artifact-viewer">
      <div className="artifact-viewer-bar">
        <div className="artifact-viewer-meta">
          <strong>{displayTitle}</strong>
          <span>
            {artifact.filename}
            {artifact.size_bytes > 0 ? ` · ${formatBytes(artifact.size_bytes)}` : ''}
          </span>
        </div>
        <div className="artifact-viewer-actions">
          {onTogglePin && (
            <button
              type="button"
              className={`artifact-pin-toolbar-btn ${artifact.pinned ? 'is-pinned' : ''}`}
              aria-pressed={Boolean(artifact.pinned)}
              onClick={() => onTogglePin(artifact)}
              title={artifact.pinned ? '取消置顶' : '置顶为定稿产物'}
            >
              {artifact.pinned ? '已置顶' : '置顶'}
            </button>
          )}
          {canArchive && (
            <button
              type="button"
              className={`artifact-kb-btn ${archiveOpen ? 'is-active' : ''}`}
              onClick={() => setArchiveOpen((v) => !v)}
            >
              存至知识库
            </button>
          )}
          {content && artifact.kind !== 'image' && (
            <button
              type="button"
              onClick={() => {
                void copyTextToClipboard(content).then((ok) => {
                  setCopied(ok);
                  if (ok) window.setTimeout(() => setCopied(false), 1800);
                });
              }}
            >
              {copied ? '已复制' : '复制'}
            </button>
          )}
          <a className="artifact-action-link" href={downloadUrl} download={artifact.filename}>
            下载
          </a>
          {onToggleFloating && (
            <button type="button" onClick={onToggleFloating} title={floating ? '停靠到右侧' : '独立浮动窗口'}>
              {floating ? '停靠' : '浮动'}
            </button>
          )}
          <button type="button" onClick={onClose} aria-label="关闭预览">
            ×
          </button>
        </div>
      </div>

      {canArchive && archiveOpen && (
        <div className="artifact-kb-drawer">
          <KnowledgePanel
            workspaceId={workspaceId}
            artifactId={artifact.id}
            artifactTitle={displayTitle}
            inline
          />
        </div>
      )}

      {truncated && (
        <p className="artifact-truncated-note">
          内容较长，当前为预览片段；请<a href={downloadUrl} download={artifact.filename}>下载完整文件</a>。
        </p>
      )}

      <div className="artifact-viewer-body">
        {csvDashboardReady ? (
          <WorkspaceCsvDashboard summaryJson={content} />
        ) : acceptanceReady ? (
          <WorkspaceInspectionSummary acceptanceJson={content} />
        ) : artifact.kind === 'echarts' || artifact.filename.toLowerCase().endsWith('.echarts.json') ? (
          <EChartsArtifactCard title="" jsonContent={content} />
        ) : artifact.kind === 'markdown' ? (
          <MarkdownContent content={content} />
        ) : artifact.kind === 'image' ? (
          <div className="artifact-image-wrap">
            <img src={inlineUrl} alt={artifact.filename} />
          </div>
        ) : csv && csv.headers.length > 0 ? (
          <div className="bp-table-scroll">
            <table className="artifact-csv-table">
              <thead>
                <tr>
                  {csv.headers.map((h, i) => (
                    <th key={i}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {csv.rows.map((row, ri) => (
                  <tr key={ri}>
                    {csv.headers.map((_, ci) => (
                      <td key={ci}>{row[ci] ?? ''}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
            {csv.more && <p className="artifact-truncated-note">仅展示前 80 行，完整数据请下载 CSV。</p>}
          </div>
        ) : (
          <pre className="artifact-pre">{content || '请下载后查看此文件。'}</pre>
        )}
      </div>
    </section>
  );
}
