import { afterEach, expect, it, vi } from 'vitest';
import { workspaceApi } from '../api/workspace';

afterEach(() => vi.unstubAllGlobals());

it('handles chunked CRLF events and a terminal event without final newlines', async () => {
  const encoder = new TextEncoder();
  const text = 'event: run_started\r\ndata: {"run_id":"r1"}\r\n\r\nevent: done\r\ndata: {"status":"succeeded"}';
  const bytes = encoder.encode(text);
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(new ReadableStream({ start(controller) { for (let i = 0; i < bytes.length; i += 7) controller.enqueue(bytes.slice(i, i + 7)); controller.close(); } }))));
  const events: string[] = [];
  await workspaceApi.streamRun('ws', { question: '任务' }, event => events.push(event.event));
  expect(events).toEqual(['run_started', 'done']);
});

it('reports a disconnected stream instead of silently claiming completion', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('event: run_started\ndata: {"run_id":"r1"}\n\n')));
  await expect(workspaceApi.streamRun('ws', { question: '任务' }, () => {})).rejects.toThrow('执行连接中断');
});
