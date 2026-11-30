import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SplitPane } from '../components/SplitPane';

describe('SplitPane', () => {
  beforeEach(() => {
    Object.defineProperty(window, 'innerWidth', { writable: true, configurable: true, value: 1280 });
    window.localStorage.clear();
  });

  it('renders left and right panes with splitter and persists keyboard resize to localStorage', () => {
    render(
      <SplitPane
        id="tasks"
        left={<div>Left Pane</div>}
        right={<div>Right Pane</div>}
        initialLeftWidth={300}
        minLeftWidth={160}
        maxLeftWidth={600}
      />,
    );

    expect(screen.getByText('Left Pane')).toBeInTheDocument();
    expect(screen.getByText('Right Pane')).toBeInTheDocument();

    const separator = screen.getByRole('separator');
    expect(separator).toHaveAttribute('aria-valuenow', '300');

    fireEvent.keyDown(separator, { key: 'ArrowRight' });
    expect(separator).toHaveAttribute('aria-valuenow', '320');
    expect(window.localStorage.getItem('boxpilot.layout.v2.tasks')).toBe('320');

    fireEvent.keyDown(separator, { key: 'Home' });
    expect(separator).toHaveAttribute('aria-valuenow', '160');
    expect(window.localStorage.getItem('boxpilot.layout.v2.tasks')).toBe('160');

    fireEvent.keyDown(separator, { key: 'Enter' });
    expect(separator).toHaveAttribute('aria-valuenow', '300');
    expect(window.localStorage.getItem('boxpilot.layout.v2.tasks')).toBeNull();
  });

  it('supports pointer drag resizing and double-click reset', () => {
    render(
      <SplitPane
        id="kb"
        left={<div>Conversations</div>}
        right={<div>Chat</div>}
        initialLeftWidth={240}
        minLeftWidth={160}
        maxLeftWidth={500}
      />,
    );

    const separator = screen.getByRole('separator');
    fireEvent.pointerDown(separator, { button: 0, clientX: 240, pointerId: 1 });
    fireEvent.pointerMove(separator, { clientX: 300, pointerId: 1 });
    fireEvent.pointerUp(separator, { clientX: 300, pointerId: 1 });

    expect(separator).toHaveAttribute('aria-valuenow', '300');
    expect(window.localStorage.getItem('boxpilot.layout.v2.kb')).toBe('300');

    fireEvent.doubleClick(separator);
    expect(separator).toHaveAttribute('aria-valuenow', '240');
    expect(window.localStorage.getItem('boxpilot.layout.v2.kb')).toBeNull();
  });

  it('calls onCollapseRight when resized near max width', () => {
    const onCollapseRight = vi.fn();
    render(
      <SplitPane
        id="collapse-test"
        left={<div>Left</div>}
        right={<div>Right</div>}
        initialLeftWidth={300}
        minLeftWidth={160}
        maxLeftWidth={500}
        onCollapseRight={onCollapseRight}
      />,
    );

    const separator = screen.getByRole('separator');
    fireEvent.keyDown(separator, { key: 'End' });
    expect(onCollapseRight).toHaveBeenCalledTimes(1);
    expect(window.localStorage.getItem('boxpilot.layout.v2.collapse-test')).toBeNull();
  });

  it('hides splitter on mobile viewport (<= 860px)', () => {
    Object.defineProperty(window, 'innerWidth', { writable: true, configurable: true, value: 800 });
    render(
      <SplitPane
        id="mobile-test"
        left={<div>Left</div>}
        right={<div>Right</div>}
        rightOpen
      />,
    );

    expect(screen.queryByRole('separator')).not.toBeInTheDocument();
  });
});
