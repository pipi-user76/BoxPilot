import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { notificationsApi } from '../api';
import type { NotificationRecord } from '../types';

const POLL_MS = 30_000;

export const NotificationsBell: React.FC = () => {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<NotificationRecord[]>([]);
  const [unread, setUnread] = useState(0);
  const wrapRef = useRef<HTMLDivElement | null>(null);

  const load = useCallback(async () => {
    if (document.hidden) return;
    try {
      const data = await notificationsApi.list(8);
      setItems(data.items);
      setUnread(data.unread || 0);
    } catch {
      // Notification polling failure should not disrupt main workflow
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => {
      void load();
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  useEffect(() => {
    const onDocClick = (event: MouseEvent) => {
      if (open && wrapRef.current && !wrapRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('click', onDocClick);
    return () => document.removeEventListener('click', onDocClick);
  }, [open]);

  const handleToggle = () => {
    const next = !open;
    setOpen(next);
    if (next) {
      void load();
    }
  };

  const handleMarkAllRead = async () => {
    try {
      await notificationsApi.markAllRead();
      await load();
    } catch {
      // Ignore transient error
    }
  };

  const handleItemClick = async (item: NotificationRecord) => {
    setOpen(false);
    if (!item.read_at) {
      try {
        await notificationsApi.markRead(item.id);
        await load();
      } catch {
        // Ignore transient error
      }
    }
  };

  return (
    <div className="bp-notify" ref={wrapRef}>
      <button
        type="button"
        className="bp-notify-btn"
        aria-label="通知"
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
        {unread > 0 && <span className="bp-notify-dot" aria-label={`${unread} 条未读通知`} />}
      </button>

      {open && (
        <div className="bp-notify-panel" role="dialog" aria-label="通知列表">
          <div className="bp-notify-head">
            <strong>通知</strong>
            <button type="button" className="bp-notify-read-all" onClick={handleMarkAllRead}>
              全部已读
            </button>
          </div>
          <div className="bp-notify-list">
            {items.length === 0 ? (
              <p className="bp-notify-empty">暂无通知</p>
            ) : (
              items.map((item) => {
                const isError = item.kind === 'error';
                return (
                  <Link
                    key={item.id}
                    to={`/task_list.html?task=${encodeURIComponent(item.task_id)}`}
                    className={`bp-notify-item ${item.read_at ? '' : 'is-unread'}`}
                    onClick={() => void handleItemClick(item)}
                  >
                    <span className={`bp-notify-kind ${isError ? 'is-error' : 'is-success'}`}>
                      {isError ? '报错' : '完成'}
                    </span>
                    <span className="bp-notify-body">
                      <strong>{item.title}</strong>
                      {item.body && <small>{item.body}</small>}
                    </span>
                  </Link>
                );
              })
            )}
          </div>
        </div>
      )}
    </div>
  );
};
