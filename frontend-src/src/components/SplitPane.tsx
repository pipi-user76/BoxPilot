import React, { useCallback, useEffect, useRef, useState } from 'react';

export interface SplitPaneProps {
  id: string;
  left: React.ReactNode;
  right?: React.ReactNode;
  rightOpen?: boolean;
  initialLeftWidth?: number;
  minLeftWidth?: number;
  maxLeftWidth?: number;
  ariaLabel?: string;
  collapseThreshold?: number;
  onCollapseRight?: () => void;
  className?: string;
}

const MOBILE_BREAKPOINT = 860;
const KEY_STEP = 20;

function readStoredWidth(storageKey: string): number | null {
  try {
    const raw = window.localStorage.getItem(storageKey);
    if (raw === null) return null;
    const n = Number(raw);
    return Number.isFinite(n) && n >= 0 && n < 10000 ? n : null;
  } catch {
    return null;
  }
}

function writeStoredWidth(storageKey: string, value: number | null): void {
  try {
    if (value === null) {
      window.localStorage.removeItem(storageKey);
    } else {
      window.localStorage.setItem(storageKey, String(Math.round(value)));
    }
  } catch {
    // Ignore storage quota or privacy mode errors
  }
}

export const SplitPane: React.FC<SplitPaneProps> = ({
  id,
  left,
  right,
  rightOpen = true,
  initialLeftWidth = 320,
  minLeftWidth = 160,
  maxLeftWidth,
  ariaLabel = '调整分栏宽度',
  collapseThreshold = 12,
  onCollapseRight,
  className = '',
}) => {
  const storageKey = `boxpilot.layout.v2.${id}`;
  const containerRef = useRef<HTMLDivElement | null>(null);
  const leftRef = useRef<HTMLDivElement | null>(null);
  const dragStateRef = useRef<{
    active: boolean;
    originX: number;
    startWidth: number;
    latestWidth: number;
  }>({
    active: false,
    originX: 0,
    startWidth: initialLeftWidth,
    latestWidth: initialLeftWidth,
  });

  const [storedWidth, setStoredWidth] = useState<number | null>(() => readStoredWidth(storageKey));
  const [isResizing, setIsResizing] = useState(false);
  const [containerWidth, setContainerWidth] = useState<number>(() =>
    typeof window !== 'undefined' ? window.innerWidth : 1200,
  );
  const [isMobile, setIsMobile] = useState<boolean>(() =>
    typeof window !== 'undefined' ? window.innerWidth <= MOBILE_BREAKPOINT : false,
  );

  useEffect(() => {
    setStoredWidth(readStoredWidth(storageKey));
  }, [storageKey]);

  useEffect(() => {
    const sync = () => {
      setIsMobile(window.innerWidth <= MOBILE_BREAKPOINT);
      const nextWidth = containerRef.current?.clientWidth || window.innerWidth || 1200;
      setContainerWidth(nextWidth);
    };
    sync();
    window.addEventListener('resize', sync);
    const ro =
      typeof ResizeObserver !== 'undefined' && containerRef.current
        ? new ResizeObserver(sync)
        : null;
    if (ro && containerRef.current) ro.observe(containerRef.current);
    return () => {
      window.removeEventListener('resize', sync);
      ro?.disconnect();
    };
  }, []);

  const getMaxWidth = useCallback((): number => {
    if (typeof maxLeftWidth === 'number') {
      return Math.max(minLeftWidth, maxLeftWidth);
    }
    const width = containerRef.current?.clientWidth || containerWidth || window.innerWidth || 1200;
    return Math.max(minLeftWidth, width - 220);
  }, [containerWidth, maxLeftWidth, minLeftWidth]);

  const clamp = useCallback(
    (value: number): number => {
      const max = getMaxWidth();
      return Math.max(minLeftWidth, Math.min(max, value));
    },
    [getMaxWidth, minLeftWidth],
  );

  const effectiveWidth = clamp(storedWidth === null ? initialLeftWidth : storedWidth);

  const resetWidth = useCallback(() => {
    setStoredWidth(null);
    writeStoredWidth(storageKey, null);
  }, [storageKey]);

  const commitWidth = useCallback(
    (next: number) => {
      const max = getMaxWidth();
      const clamped = clamp(next);
      if (onCollapseRight && clamped >= max - collapseThreshold) {
        setStoredWidth(null);
        writeStoredWidth(storageKey, null);
        onCollapseRight();
        return;
      }
      setStoredWidth(clamped);
      writeStoredWidth(storageKey, clamped);
    },
    [clamp, collapseThreshold, getMaxWidth, onCollapseRight, storageKey],
  );

  const handlePointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0 || !rightOpen || isMobile) return;
    const currentWidth = leftRef.current?.getBoundingClientRect().width || effectiveWidth;
    dragStateRef.current = {
      active: true,
      originX: event.clientX,
      startWidth: currentWidth,
      latestWidth: currentWidth,
    };
    setIsResizing(true);
    if (typeof event.currentTarget.setPointerCapture === 'function') {
      try {
        event.currentTarget.setPointerCapture(event.pointerId);
      } catch {
        // jsdom / synthetic events may not support pointer capture
      }
    }
    event.preventDefault();
  };

  const handlePointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!dragStateRef.current.active) return;
    const delta = event.clientX - dragStateRef.current.originX;
    const next = clamp(dragStateRef.current.startWidth + delta);
    dragStateRef.current.latestWidth = next;
    setStoredWidth(next);
  };

  const finishDrag = () => {
    if (!dragStateRef.current.active) return;
    dragStateRef.current.active = false;
    setIsResizing(false);
    commitWidth(dragStateRef.current.latestWidth);
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (!rightOpen || isMobile) return;
    if (event.key === 'Enter') {
      event.preventDefault();
      resetWidth();
      return;
    }
    if (event.key === 'Home') {
      event.preventDefault();
      commitWidth(minLeftWidth);
      return;
    }
    if (event.key === 'End') {
      event.preventDefault();
      commitWidth(getMaxWidth());
      return;
    }
    if (event.key === 'ArrowLeft') {
      event.preventDefault();
      commitWidth(effectiveWidth - KEY_STEP);
      return;
    }
    if (event.key === 'ArrowRight') {
      event.preventDefault();
      commitWidth(effectiveWidth + KEY_STEP);
    }
  };

  const showSplitter = rightOpen && !isMobile;

  return (
    <div
      ref={containerRef}
      className={`bp-split-pane ${rightOpen ? 'is-right-open' : ''} ${
        isResizing ? 'is-resizing' : ''
      } ${className}`.trim()}
      data-split-id={id}
    >
      <div
        ref={leftRef}
        className="bp-split-left"
        style={showSplitter ? { width: `${Math.round(effectiveWidth)}px` } : undefined}
      >
        {left}
      </div>
      {showSplitter && (
        <div
          role="separator"
          tabIndex={0}
          aria-orientation="vertical"
          aria-label={ariaLabel}
          aria-valuemin={minLeftWidth}
          aria-valuemax={Math.round(getMaxWidth())}
          aria-valuenow={Math.round(effectiveWidth)}
          title="拖动调整；双击或 Enter 恢复自动宽度"
          className="bp-split-splitter"
          data-split={id}
          onDoubleClick={resetWidth}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={finishDrag}
          onPointerCancel={finishDrag}
          onKeyDown={handleKeyDown}
        />
      )}
      {rightOpen && <div className="bp-split-right">{right}</div>}
    </div>
  );
};
