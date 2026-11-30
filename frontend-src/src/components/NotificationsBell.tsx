import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { notificationsApi } from '../api';
import type { NotificationRecord } from '../types';

const POLL_MS = 30_000;

function formatNotifyTime(value: string): string {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${date.getMonth() + 1}/${date.getDate()} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export const NotificationsBell: React.FC = () => {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<NotificationRecord[]>([]);
  const [unread, setUnread] = useState(0);
  const [loading, setLoading] = useState(false);
  const [markingAll, setMarkingAll] = useState(false);
  const wrapRef = useRef<HTMLDivElement | null>(null);

  const load = useCallback(async (force = false) => {
    if (!force && document.hidden) return;
    setLoading(true);
    try {
      const data = await notificationsApi.list(12);
      setItems(Array.isArray(data.items) ? data.items : []);
      setUnread(typeof data.unread === 'number' ? data.unread : 0);
    } catch {
      // Notification polling failure should not disrupt main workflow
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(true);
    const timer = window.setInterval(() => {
      void load(false);
    }, POLL_MS);
    const onVisibility = () => {
      if (!document.hidden) {
        void load(true);
      }
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [load]);

  useEffect(() => {
    if (!open) return;
    const onDocClick = (event: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setOpen(false);
      }
    };
    document.addEventListener('click', onDocClick);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('click', onDocClick);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  const handleToggle = () => {
    const next = !open;
    setOpen(next);
    if (next) {
      void load(true);
    }
  };

  const handleMarkAllRead = async () => {
    if (markingAll || unread === 0) return;
    setMarkingAll(true);
    try {
      await notificationsApi.markAllRead();
      const nowIso = new Date().toISOString();
      setItems((prev) => prev.map((item) => (item.read_at ? item : { ...item, read_at: nowIso })));
      setUnread(0);
      await load(true);
    } catch {
      // Ignore transient error
    } finally {
      setMarkingAll(false);
    }
  };

  const markSingleRead = async (item: NotificationRecord) => {
    if (item.read_at) return;
    const nowIso = new Date().toISOString();
    setItems((prev) =>
      prev.map((row) => (row.id === item.id ? { ...row, read_at: nowIso } : row)),
    );
    setUnread((prev) => Math.max(0, prev - 1));
    try {
      await notificationsApi.markRead(item.id);
    } catch {
      await load(true);
    }
  };

  const handleItemClick = (item: NotificationRecord) => {
    setOpen(false);
    if (!item.read_at) {
      void markSingleRead(item);
    }
  };

  const badgeText = unread > 99 ? '99+' : String(unread);

  return (
    <div className="bp-notify" ref={wrapRef}>
      <button
        type="button"
        className="bp-notify-btn"
        aria-label={unread > 0 ? `通知（${unread} 条未读）` : '通知'}
        aria-expanded={open}
        onClick={handleToggle}
      >
        <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.7">
          <path
            d="M18 8a6 6 0 1 0-12 0c0 6-2 7-2 7h16s-2-1-2-7"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <path d="M10.3 20a2 2 0 0 0 3.4 0" strokeLinecap="round" />
        </svg>
        {unread > 0 && (
          <span
            className="bp-notify-badge"
            data-testid="notify-unread-badge"
            aria-label={`${unread} 条未读通知`}
            style={{
              position: 'absolute',
              top: '-4px',
              right: '-4px',
              minWidth: '18px',
              height: '18px',
              padding: '0 4px',
              borderRadius: '999px',
              background: 'var(--danger, #c2413a)',
              color: '#fff',
              fontSize: '11px',
              fontWeight: 700,
              lineHeight: '18px',
              textAlign: 'center',
              boxShadow: '0 0 0 2px var(--surface, #fff)',
            }}
          >
            {badgeText}
          </span>
        )}
      </button>

      {open && (
        <div className="bp-notify-panel" role="dialog" aria-label="通知列表">
          <div className="bp-notify-head">
            <strong>通知{unread > 0 ? `（${unread}）` : ''}</strong>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
              <button
                type="button"
                className="bp-notify-read-all"
                onClick={() => void load(true)}
                disabled={loading}
              >
                {loading ? '刷新中…' : '刷新'}
              </button>
              <button
                type="button"
                className="bp-notify-read-all"
                onClick={() => void handleMarkAllRead()}
                disabled={markingAll || unread === 0}
              >
                全部已读
              </button>
            </div>
          </div>
          <div className="bp-notify-list">
            {items.length === 0 ? (
              <p className="bp-notify-empty">暂无通知</p>
            ) : (
              items.map((item) => {
                const isError = item.kind === 'error';
                const timeLabel = formatNotifyTime(item.created_at);
                return (
                  <div
                    key={item.id}
                    className={`bp-notify-item ${item.read_at ? '' : 'is-unread'}`}
                    style={{ alignItems: 'center' }}
                  >
                    <Link
                      to={`/task_list.html?task=${encodeURIComponent(item.task_id)}`}
                      onClick={() => handleItemClick(item)}
                      style={{
                        display: 'flex',
                        alignItems: 'flex-start',
                        gap: '10px',
                        flex: 1,
                        minWidth: 0,
                      }}
                    >
                      <span className={`bp-notify-kind ${isError ? 'is-error' : 'is-success'}`}>
                        {isError ? '报错' : '完成'}
                      </span>
                      <span className="bp-notify-body" style={{ flex: 1 }}>
                        <strong>{item.title}</strong>
                        {item.body && <small>{item.body}</small>}
                        {timeLabel && <small>{timeLabel}</small>}
                      </span>
                    </Link>
                    {!item.read_at && (
                      <button
                        type="button"
                        className="bp-notify-read-all"
                        aria-label={`标记「${item.title}」为已读`}
                        onClick={() => void markSingleRead(item)}
                        style={{ flex: 'none', whiteSpace: 'nowrap' }}
                      >
                        已读
                      </button>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </div>
      )}
    </div>
  );
};
