import { useMemo, useState } from 'react';
import { INSPECTION_VERDICT_LABELS } from '../tasks/constants';

interface InspectionCheck {
  id: string;
  label?: string;
  status: string;
  reason?: string;
}

interface InspectionIssue {
  id: string;
  level: string;
  message: string;
  evidence?: string;
}

export function parseAcceptanceJson(raw: string): Record<string, unknown> | null {
  if (!raw.trim()) return null;
  try {
    const data = JSON.parse(raw) as unknown;
    if (!data || typeof data !== 'object' || Array.isArray(data)) return null;
    const obj = data as Record<string, unknown>;
    if (obj.report_version === 2 || typeof obj.passed === 'boolean') return obj;
    return null;
  } catch {
    return null;
  }
}

export function WorkspaceInspectionSummary({ acceptanceJson }: { acceptanceJson: string }) {
  const report = useMemo(() => parseAcceptanceJson(acceptanceJson), [acceptanceJson]);
  const [showRaw, setShowRaw] = useState(false);

  if (!report) return null;

  const isV2 = report.report_version === 2;
  const overall = isV2
    ? String(report.overall || 'WARN')
    : report.passed
      ? 'PASS'
      : 'FAIL';
  const counts = (report.counts || {}) as Record<string, number>;
  const checks = (Array.isArray(report.checks) ? report.checks : []) as InspectionCheck[];
  const issues = (Array.isArray(report.issues) ? report.issues : []) as InspectionIssue[];

  return (
    <div className="ws-inspect-summary" data-testid="workspace-inspection-summary">
      <div className="ws-inspect-header">
        <span className={`ws-verdict ws-verdict-${overall.toLowerCase()}`}>
          {overall} · {INSPECTION_VERDICT_LABELS[overall] || overall}
        </span>
        {isV2 && (
          <span className="ws-inspect-counts">
            通过 {counts.PASS || 0} · 未通过 {counts.FAIL || 0} · 需关注 {counts.WARN || 0} · 未完成{' '}
            {counts.ERROR || 0} · 不适用 {counts.NA || 0}
          </span>
        )}
        <button type="button" onClick={() => setShowRaw((v) => !v)}>
          {showRaw ? '返回总览' : '原始 JSON'}
        </button>
      </div>

      {showRaw ? (
        <pre className="artifact-pre">{acceptanceJson}</pre>
      ) : (
        <>
          {issues.length > 0 && (
            <div className="ws-inspect-section">
              <strong>问题清单 ({issues.length})</strong>
              <ul className="ws-inspect-list">
                {issues.map((issue) => (
                  <li key={issue.id}>
                    <span className="ws-inspect-tag">{issue.level}</span>
                    <span>
                      [{issue.id}] {issue.message}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {checks.length > 0 && (
            <div className="bp-table-scroll">
              <table className="artifact-csv-table">
                <thead>
                  <tr>
                    <th>检查项</th>
                    <th>结论</th>
                    <th>说明</th>
                  </tr>
                </thead>
                <tbody>
                  {checks.map((item) => (
                    <tr key={item.id}>
                      <td>{item.label || item.id}</td>
                      <td>{item.status}</td>
                      <td>{item.reason || '-'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </div>
  );
}
