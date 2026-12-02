import React, { useEffect, useRef, useState } from 'react';

export interface FloatingPanelProps {
  title: string;
  onClose: () => void;
  children: React.ReactNode;
}

const MIN_W = 360;
const MIN_H = 260;

export const FloatingPanel: React.FC<FloatingPanelProps> = ({ title, onClose, children }) => {
  const [maximized, setMaximized] = useState(false);
  const [box, setBox] = useState(() => {
    const vw = typeof window !== 'undefined' ? window.innerWidth : 1280;
    const vh = typeof window !== 'undefined' ? window.innerHeight : 800;
    const w = Math.min(820, Math.max(MIN_W, vw - 120));
    const h = Math.min(640, Math.max(MIN_H, vh - 120));
    return { x: Math.max(24, Math.round((vw - w) / 2)), y: Math.max(48, Math.round((vh - h) / 2)), w, h };
  });

  const dragRef = useRef<{
    mode: 'move' | 'resize' | null;
    startX: number;
    startY: number;
    origin: { x: number; y: number; w: number; h: number };
  }>({ mode: null, startX: 0, startY: 0, origin: box });

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  const startDrag = (mode: 'move' | 'resize', event: React.PointerEvent<HTMLElement>) => {
    if (event.button !== 0 || maximized) return;
    if ((event.target as HTMLElement).closest('button, a')) return;
    dragRef.current = { mode, startX: event.clientX, startY: event.clientY, origin: box };
    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
      // ignore in synthetic environments
    }
    event.preventDefault();
  };

  const onPointerMove = (event: React.PointerEvent<HTMLElement>) => {
    const { mode, startX, startY, origin } = dragRef.current;
    if (!mode) return;
    const dx = event.clientX - startX;
    const dy = event.clientY - startY;
    const vw = window.innerWidth || 1280;
    const vh = window.innerHeight || 800;

    if (mode === 'move') {
      const x = Math.max(8, Math.min(vw - 120, origin.x + dx));
      const y = Math.max(8, Math.min(vh - 64, origin.y + dy));
      setBox((prev) => ({ ...prev, x, y }));
    } else {
      const w = Math.max(MIN_W, Math.min(vw - origin.x - 8, origin.w + dx));
      const h = Math.max(MIN_H, Math.min(vh - origin.y - 8, origin.h + dy));
      setBox((prev) => ({ ...prev, w, h }));
    }
  };

  const endDrag = () => {
    dragRef.current.mode = null;
  };

  const style: React.CSSProperties = maximized
    ? { left: 16, top: 16, width: 'calc(100vw - 32px)', height: 'calc(100dvh - 32px)' }
    : { left: box.x, top: box.y, width: box.w, height: box.h };

  return (
    <div
      className={`bp-floating-panel ${maximized ? 'is-maximized' : ''}`}
      style={style}
      role="dialog"
      aria-label={title}
      onPointerMove={onPointerMove}
      onPointerUp={endDrag}
      onPointerCancel={endDrag}
    >
      <div
        className="bp-floating-head"
        onPointerDown={(e) => startDrag('move', e)}
        onDoubleClick={() => setMaximized((prev) => !prev)}
        title="拖动移动窗口；双击切换全屏"
      >
        <span className="bp-floating-title">{title}</span>
        <div className="bp-floating-controls">
          <button
            type="button"
            onClick={() => setMaximized((prev) => !prev)}
            aria-label={maximized ? '还原窗口' : '最大化窗口'}
          >
            {maximized ? '还原' : '全屏'}
          </button>
          <button type="button" onClick={onClose} aria-label="关闭浮动窗口">
            ×
          </button>
        </div>
      </div>
      <div className="bp-floating-body">{children}</div>
      {!maximized && (
        <div
          className="bp-floating-resize"
          role="separator"
          aria-label="拖动调整窗口大小"
          title="拖动缩放窗口"
          onPointerDown={(e) => startDrag('resize', e)}
        />
      )}
    </div>
  );
};
