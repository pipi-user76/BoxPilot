import { useState } from 'react';
import { apiRequest } from '../../api/client';

export function WikiHistory({ workspaceId, slug, onRestore }: { workspaceId: string; slug: string; onRestore: (content: string) => void }) {
  const [history, setHistory] = useState<Array<{ revision: string; content: string; created_at: string }>>([]);
  const [notice, setNotice] = useState('');
  return <details onToggle={e => {
    if (e.currentTarget.open) void apiRequest<typeof history>(`/workspaces/${workspaceId}/wiki/${encodeURIComponent(slug)}/revisions`).then(setHistory).catch(() => setNotice('历史版本读取失败'));
  }}><summary>历史版本与恢复</summary><p>恢复只填入编辑草稿；审核并保存后才发布，已有历史继续保留。</p>{history.map(item => <div key={item.revision}><span>{item.created_at}</span> <button type="button" onClick={() => onRestore(item.content)}>恢复到草稿</button><details><summary>查看历史内容</summary><pre style={{ whiteSpace: 'pre-wrap' }}>{item.content}</pre></details></div>)}{notice && <p>{notice}</p>}</details>;
}
