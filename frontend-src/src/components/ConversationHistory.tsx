import { useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { workspaceApi } from '../api';
import type { WorkspaceRecord } from '../types';

export function ConversationHistory() {
  const location = useLocation();
  const [sessions, setSessions] = useState<WorkspaceRecord[]>([]);
  const [error, setError] = useState(false);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    let current = true;
    const load = () => { void workspaceApi.list().then(list => { if (current) { if (!Array.isArray(list)) { setError(true); return; } setSessions(list); setError(false); } }).catch(() => { if (current) setError(true); }); };
    load();
    window.addEventListener('boxpilot:sessions-changed', load);
    return () => { current = false; window.removeEventListener('boxpilot:sessions-changed', load); };
  }, [location.key]);
  const active = location.pathname.startsWith('/agent') ? new URLSearchParams(location.search).get('workspace') : null;
  return <section className={`bp-chat-history ${open ? 'is-open' : ''}`} aria-label="会话历史">
    <button className="bp-chat-toggle" onClick={() => setOpen(!open)} aria-expanded={open}>会话</button>
    <div className="bp-chat-history-content"><Link className="bp-chat-new" to="/work" onClick={() => setOpen(false)}>＋ 新建会话</Link><h2>最近</h2>
    <div className="bp-chat-history-list">{sessions.map(session => <Link key={session.id} to={`/agent?workspace=${encodeURIComponent(session.id)}`} title={session.name} aria-current={session.id === active ? 'page' : undefined} onClick={() => setOpen(false)}>{session.name}</Link>)}
    {error ? <p role="status">会话暂未读取，切换页面可重试</p> : sessions.length === 0 && <p>暂无历史会话</p>}</div></div>
  </section>;
}
