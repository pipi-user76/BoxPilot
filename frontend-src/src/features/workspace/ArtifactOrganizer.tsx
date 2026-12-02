import { useEffect, useMemo, useState } from 'react';
import type { AgentArtifactRecord, AgentRunRecord } from '../../types';
import {
  artifactDisplayTitle,
  artifactGroup,
  artifactKindTag,
  artifactTier,
  formatBytes,
  type ArtifactGroupKey,
} from './ArtifactViewer';

export type ArtifactViewMode = 'round' | 'type';

export interface ArtifactVersionInfo {
  version: number;
  total: number;
}

export interface ArtifactStack {
  key: string;
  latest: AgentArtifactRecord;
  history: AgentArtifactRecord[];
}

const PRIMARY_GROUPS: ArtifactGroupKey[] = ['report', 'chart'];
const PROCESS_GROUPS: ArtifactGroupKey[] = ['data', 'other'];

const GROUP_LABELS: Record<ArtifactGroupKey, string> = {
  report: '报告与结论',
  chart: '图表与截图',
  data: '数据文件',
  other: '其他产物',
};

function compareAsc(a: AgentArtifactRecord, b: AgentArtifactRecord): number {
  const ta = Date.parse(a.created_at);
  const tb = Date.parse(b.created_at);
  if (Number.isFinite(ta) && Number.isFinite(tb) && ta !== tb) return ta - tb;
  const cmp = a.created_at.localeCompare(b.created_at);
  if (cmp !== 0) return cmp;
  return a.id.localeCompare(b.id);
}

export function artifactVersionKey(art: AgentArtifactRecord): string {
  return art.filename.trim().toLowerCase();
}

export function buildVersionMeta(
  artifacts: AgentArtifactRecord[],
): Map<string, ArtifactVersionInfo> {
  const buckets = new Map<string, AgentArtifactRecord[]>();
  for (const art of artifacts) {
    const key = artifactVersionKey(art);
    const list = buckets.get(key);
    if (list) list.push(art);
    else buckets.set(key, [art]);
  }
  const map = new Map<string, ArtifactVersionInfo>();
  for (const list of buckets.values()) {
    if (list.length <= 1) continue;
    const ordered = [...list].sort(compareAsc);
    ordered.forEach((art, idx) => {
      map.set(art.id, { version: idx + 1, total: ordered.length });
    });
  }
  return map;
}

export function stackArtifactsByFilename(
  items: AgentArtifactRecord[],
  versionMeta: Map<string, ArtifactVersionInfo>,
): ArtifactStack[] {
  const buckets = new Map<string, AgentArtifactRecord[]>();
  for (const art of items) {
    const key = artifactVersionKey(art);
    const list = buckets.get(key);
    if (list) list.push(art);
    else buckets.set(key, [art]);
  }
  const stacks: ArtifactStack[] = [];
  for (const [key, list] of buckets.entries()) {
    const newestFirst = [...list].sort((a, b) => {
      const va = versionMeta.get(a.id)?.version ?? 0;
      const vb = versionMeta.get(b.id)?.version ?? 0;
      if (va !== vb) return vb - va;
      return compareAsc(b, a);
    });
    stacks.push({
      key,
      latest: newestFirst[0],
      history: newestFirst.slice(1),
    });
  }
  stacks.sort((a, b) => compareAsc(b.latest, a.latest));
  return stacks;
}

function summarizePrompt(question: string): string {
  const firstLine = (question || '').trim().split('\n')[0] || '对话轮次';
  return firstLine.length > 26 ? `${firstLine.slice(0, 26)}…` : firstLine;
}

export function ArtifactOrganizer({
  artifacts,
  runs,
  selectedArtifactId,
  pinningIds,
  onSelect,
  onTogglePin,
}: {
  artifacts: AgentArtifactRecord[];
  runs: AgentRunRecord[];
  selectedArtifactId?: string;
  pinningIds?: Set<string>;
  onSelect: (artifact: AgentArtifactRecord) => void;
  onTogglePin: (artifact: AgentArtifactRecord) => void;
}) {
  const [viewMode, setViewMode] = useState<ArtifactViewMode>('round');
  const [openOverrides, setOpenOverrides] = useState<Record<string, boolean>>({});
  const [expandedStacks, setExpandedStacks] = useState<Record<string, boolean>>({});

  const versionMeta = useMemo(() => buildVersionMeta(artifacts), [artifacts]);

  const runIndexMap = useMemo(() => {
    const ordered = [...runs].sort((a, b) => a.created_at.localeCompare(b.created_at));
    const map = new Map<string, { order: number; question: string; createdAt: string }>();
    ordered.forEach((run, idx) => {
      map.set(run.id, {
        order: idx + 1,
        question: run.question,
        createdAt: run.created_at,
      });
    });
    return map;
  }, [runs]);

  const pinnedArtifacts = useMemo(
    () => artifacts.filter((a) => Boolean(a.pinned)).sort((a, b) => compareAsc(b, a)),
    [artifacts],
  );

  // 按轮次分桶（最新轮次排最前）
  const roundBuckets = useMemo(() => {
    const byRun = new Map<string, AgentArtifactRecord[]>();
    const orphan: AgentArtifactRecord[] = [];
    for (const art of artifacts) {
      if (runIndexMap.has(art.run_id)) {
        const list = byRun.get(art.run_id);
        if (list) list.push(art);
        else byRun.set(art.run_id, [art]);
      } else {
        orphan.push(art);
      }
    }
    const buckets: Array<{
      key: string;
      label: string;
      subtitle: string;
      order: number;
      items: AgentArtifactRecord[];
      primary: AgentArtifactRecord[];
      process: AgentArtifactRecord[];
    }> = [];
    for (const [runId, items] of byRun.entries()) {
      const meta = runIndexMap.get(runId)!;
      const primary = items.filter((a) => artifactTier(a) === 'primary');
      const process = items.filter((a) => artifactTier(a) === 'process');
      buckets.push({
        key: runId,
        label: `第 ${meta.order} 轮`,
        subtitle: summarizePrompt(meta.question),
        order: meta.order,
        items,
        primary,
        process,
      });
    }
    buckets.sort((a, b) => b.order - a.order);
    if (orphan.length > 0) {
      buckets.push({
        key: '__earlier__',
        label: '更早轮次',
        subtitle: '历史产物',
        order: 0,
        items: orphan,
        primary: orphan.filter((a) => artifactTier(a) === 'primary'),
        process: orphan.filter((a) => artifactTier(a) === 'process'),
      });
    }
    return buckets;
  }, [artifacts, runIndexMap]);

  const latestBucketKey = roundBuckets[0]?.key || '';

  // 默认聚焦最新交付：当最新交付轮次变化时，重置手动展开状态，确保仅最新轮次展开
  useEffect(() => {
    setOpenOverrides({});
  }, [latestBucketKey]);

  // 当用户从左侧点击某历史轮次产物时，自动展开其所在轮次
  useEffect(() => {
    if (!selectedArtifactId) return;
    const target = artifacts.find((a) => a.id === selectedArtifactId);
    if (!target) return;
    const key = runIndexMap.has(target.run_id) ? target.run_id : '__earlier__';
    setOpenOverrides((prev) => (prev[key] === true ? prev : { ...prev, [key]: true }));
  }, [selectedArtifactId, artifacts, runIndexMap]);

  // 按类型分桶（主交付物 vs 过程产物，且同名版本叠放）
  const typeSections = useMemo(() => {
    const byGroup: Record<ArtifactGroupKey, AgentArtifactRecord[]> = {
      report: [],
      chart: [],
      data: [],
      other: [],
    };
    for (const art of artifacts) {
      byGroup[artifactGroup(art)].push(art);
    }
    const primary = PRIMARY_GROUPS.map((key) => ({
      key,
      label: GROUP_LABELS[key],
      stacks: stackArtifactsByFilename(byGroup[key], versionMeta),
      count: byGroup[key].length,
    })).filter((g) => g.count > 0);
    const process = PROCESS_GROUPS.map((key) => ({
      key,
      label: GROUP_LABELS[key],
      stacks: stackArtifactsByFilename(byGroup[key], versionMeta),
      count: byGroup[key].length,
    })).filter((g) => g.count > 0);
    return {
      primary,
      process,
      primaryCount: primary.reduce((sum, g) => sum + g.count, 0),
      processCount: process.reduce((sum, g) => sum + g.count, 0),
    };
  }, [artifacts, versionMeta]);

  function renderCard(
    art: AgentArtifactRecord,
    opts?: {
      showRoundTag?: boolean;
      compact?: boolean;
      historyToggle?: { count: number; expanded: boolean; onToggle: () => void };
    },
  ) {
    const title = artifactDisplayTitle(art);
    const vInfo = versionMeta.get(art.id);
    const runMeta = runIndexMap.get(art.run_id);
    const isPinned = Boolean(art.pinned);
    const isPinning = Boolean(pinningIds?.has(art.id));
    return (
      <div
        key={art.id}
        className={`artifact-card-row ${opts?.compact ? 'is-compact' : ''} ${selectedArtifactId === art.id ? 'is-selected' : ''}`}
      >
        <button
          type="button"
          className={`conversation-artifact ${selectedArtifactId === art.id ? 'is-selected' : ''}`}
          onClick={() => onSelect(art)}
        >
          <div className="conversation-artifact-top">
            <strong className="artifact-card-title">{title}</strong>
            <div className="artifact-card-badges">
              {vInfo && (
                <span
                  className="artifact-version-badge"
                  title={`同名产物共 ${vInfo.total} 个版本，当前为第 ${vInfo.version} 版`}
                >
                  v{vInfo.version}
                </span>
              )}
              <span className="conversation-artifact-badge">{artifactKindTag(art)}</span>
            </div>
          </div>
          <small>
            {opts?.showRoundTag && runMeta ? `第 ${runMeta.order} 轮 · ` : ''}
            {art.filename}
            {art.size_bytes > 0 ? ` · ${formatBytes(art.size_bytes)}` : ''}
          </small>
        </button>
        <div className="artifact-card-side-actions">
          <button
            type="button"
            className={`artifact-pin-btn ${isPinned ? 'is-pinned' : ''}`}
            aria-label={isPinned ? `取消置顶 ${title}` : `置顶产物 ${title}`}
            aria-pressed={isPinned}
            title={isPinned ? '取消置顶' : '置顶为定稿'}
            disabled={isPinning}
            onClick={() => onTogglePin(art)}
          >
            {isPinned ? '★' : '☆'}
          </button>
        </div>
        {opts?.historyToggle && (
          <button
            type="button"
            className="artifact-history-toggle"
            aria-expanded={opts.historyToggle.expanded}
            onClick={opts.historyToggle.onToggle}
          >
            {opts.historyToggle.expanded
              ? `收起历史版本（${opts.historyToggle.count}）`
              : `历史版本（${opts.historyToggle.count}）`}
          </button>
        )}
      </div>
    );
  }

  function renderStacks(stacks: ArtifactStack[], scopeKey: string, showRoundTag: boolean) {
    return stacks.map((stack) => {
      const stackId = `${scopeKey}:${stack.key}`;
      const hasHistory = stack.history.length > 0;
      const expanded = Boolean(expandedStacks[stackId]);
      return (
        <div key={stackId} className={`artifact-stack ${hasHistory ? 'has-history' : ''}`}>
          {renderCard(stack.latest, {
            showRoundTag,
            historyToggle: hasHistory
              ? {
                  count: stack.history.length,
                  expanded,
                  onToggle: () =>
                    setExpandedStacks((prev) => ({ ...prev, [stackId]: !prev[stackId] })),
                }
              : undefined,
          })}
          {hasHistory && expanded && (
            <div className="artifact-stack-history" aria-label={`${stack.latest.filename} 历史版本`}>
              {stack.history.map((older) =>
                renderCard(older, { showRoundTag: true, compact: true }),
              )}
            </div>
          )}
        </div>
      );
    });
  }

  return (
    <div className="artifact-organizer">
      <div className="artifact-view-toolbar">
        <div className="artifact-view-switch" role="tablist" aria-label="成果编排视图">
          <button
            type="button"
            role="tab"
            aria-selected={viewMode === 'round'}
            className={viewMode === 'round' ? 'active' : ''}
            onClick={() => setViewMode('round')}
          >
            按轮次
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={viewMode === 'type'}
            className={viewMode === 'type' ? 'active' : ''}
            onClick={() => setViewMode('type')}
          >
            按类型
          </button>
        </div>
        <span className="artifact-view-summary">
          {viewMode === 'round'
            ? `共 ${roundBuckets.length} 轮`
            : `核心 ${typeSections.primaryCount} · 过程 ${typeSections.processCount}`}
        </span>
      </div>

      {pinnedArtifacts.length > 0 && (
        <section className="artifact-pinned-section" aria-label="置顶定稿">
          <div className="artifact-section-head">
            <h4>置顶定稿（{pinnedArtifacts.length}）</h4>
          </div>
          {pinnedArtifacts.map((art) => renderCard(art, { showRoundTag: true }))}
        </section>
      )}

      {viewMode === 'round' ? (
        <div className="artifact-round-list">
          {roundBuckets.map((bucket, idx) => {
            const isLatest = idx === 0;
            const isOpen = openOverrides[bucket.key] ?? isLatest;
            const primaryStacks = stackArtifactsByFilename(bucket.primary, versionMeta);
            const processStacks = stackArtifactsByFilename(bucket.process, versionMeta);
            return (
              <section
                key={bucket.key}
                className={`artifact-round-bucket ${isLatest ? 'is-latest' : ''}`}
              >
                <button
                  type="button"
                  className="artifact-round-header"
                  aria-expanded={isOpen}
                  onClick={() =>
                    setOpenOverrides((prev) => ({
                      ...prev,
                      [bucket.key]: !(prev[bucket.key] ?? isLatest),
                    }))
                  }
                >
                  <span className="artifact-round-caret" aria-hidden="true">
                    {isOpen ? '▾' : '▸'}
                  </span>
                  {isLatest && <span className="artifact-latest-pill">最新</span>}
                  <span className="artifact-round-label">{bucket.label}</span>
                  <span className="artifact-round-sub">{bucket.subtitle}</span>
                  <span className="artifact-round-count">{bucket.items.length} 份</span>
                </button>
                {isOpen && (
                  <div className="artifact-round-body">
                    {primaryStacks.length > 0 && (
                      <div className="artifact-tier-block">
                        <div className="artifact-tier-label">
                          主交付物（{bucket.primary.length}）
                        </div>
                        {renderStacks(primaryStacks, `round:${bucket.key}:primary`, false)}
                      </div>
                    )}
                    {processStacks.length > 0 && (
                      <details
                        className="artifact-process-drawer"
                        open={primaryStacks.length === 0}
                      >
                        <summary>过程与数据产物（{bucket.process.length}）</summary>
                        <div className="artifact-process-body">
                          {renderStacks(processStacks, `round:${bucket.key}:process`, false)}
                        </div>
                      </details>
                    )}
                  </div>
                )}
              </section>
            );
          })}
        </div>
      ) : (
        <div className="artifact-type-list">
          {typeSections.primary.length > 0 && (
            <div className="artifact-tier-block">
              <div className="artifact-tier-label">
                主交付物（{typeSections.primaryCount}）
              </div>
              {typeSections.primary.map((group) => (
                <div key={group.key} className="artifact-group">
                  <h4>{group.label}</h4>
                  {renderStacks(group.stacks, `type:${group.key}`, true)}
                </div>
              ))}
            </div>
          )}
          {typeSections.process.length > 0 && (
            <details
              className="artifact-process-drawer"
              open={typeSections.primaryCount === 0}
            >
              <summary>过程与数据产物（{typeSections.processCount}）</summary>
              <div className="artifact-process-body">
                {typeSections.process.map((group) => (
                  <div key={group.key} className="artifact-group">
                    <h4>{group.label}</h4>
                    {renderStacks(group.stacks, `type:${group.key}`, true)}
                  </div>
                ))}
              </div>
            </details>
          )}
        </div>
      )}
    </div>
  );
}
