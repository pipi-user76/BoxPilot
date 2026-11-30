import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { KbPage } from '../pages/KbPage';
import type { KbDocumentSummary, KnowledgeBaseRecord } from '../types';

function makeKb(overrides: Partial<KnowledgeBaseRecord> = {}): KnowledgeBaseRecord {
  return {
    id: 'kb-1',
    name: '产品资料库',
    note: '调研与产品文档',
    owner_id: 'u1',
    created_at: '2026-05-01T00:00:00Z',
    ...overrides,
  };
}

function makeDoc(overrides: Partial<KbDocumentSummary> = {}): KbDocumentSummary {
  return {
    id: 'doc-1',
    kb_id: 'kb-1',
    task_id: null,
    title: '架构设计.md',
    url: '',
    preview: 'BoxPilot 系统架构与模块边界说明',
    chunk_count: 5,
    created_at: '2026-05-01T09:00:00Z',
    artifact_name: null,
    kind: 'text',
    orphaned: false,
    ...overrides,
  };
}

function createSseStream(chunks: string[], hangAfterFirst = false): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream<Uint8Array>({
    start(controller) {
      if (hangAfterFirst) {
        if (chunks[0]) {
          controller.enqueue(encoder.encode(chunks[0]));
        }
        return;
      }
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
}

function renderKb() {
  return render(
    <MemoryRouter initialEntries={['/kb.html']}>
      <KbPage />
    </MemoryRouter>,
  );
}

describe('KbPage', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders dual SplitPane layout, manages KB/docs/multi-select scope, uploads & refreshes docs', async () => {
    const user = userEvent.setup();
    let bases: KnowledgeBaseRecord[] = [makeKb()];
    let docs: KbDocumentSummary[] = [
      makeDoc({ id: 'doc-1', title: '架构设计.md', kind: 'text' }),
      makeDoc({ id: 'doc-2', title: '官网摘要', kind: 'web_digest' }),
    ];
    let refreshedDocId = '';

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || 'GET';
      if (url === '/kb' && method === 'GET') {
        return new Response(JSON.stringify(bases), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/kb' && method === 'POST') {
        const body = JSON.parse(String(init?.body)) as { name: string; note: string };
        const created = makeKb({ id: 'kb-2', name: body.name, note: body.note });
        bases = [...bases, created];
        return new Response(JSON.stringify(created), {
          status: 201,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url.endsWith('/documents') && method === 'GET') {
        return new Response(JSON.stringify(docs), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url.includes('/conversations') && method === 'GET') {
        return new Response(
          JSON.stringify([{ id: 'default', title: '架构讨论', count: 1, updated_at: '2026-05-01T10:00:00Z' }]),
          { status: 200, headers: { 'content-type': 'application/json' } },
        );
      }
      if (url.includes('/messages') && method === 'GET') {
        return new Response(JSON.stringify([]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/kb/kb-1/upload' && method === 'POST') {
        const uploaded = makeDoc({ id: 'doc-3', title: 'guide.txt', kind: 'text' });
        docs = [...docs, uploaded];
        return new Response(JSON.stringify(uploaded), {
          status: 201,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/kb/kb-1/documents/doc-1/refresh' && method === 'POST') {
        refreshedDocId = 'doc-1';
        return new Response(JSON.stringify(docs[0]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/kb/kb-1/documents/doc-2' && method === 'DELETE') {
        docs = docs.filter((d) => d.id !== 'doc-2');
        return new Response(null, { status: 204 });
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });

    const { container } = renderKb();

    // Dual SplitPane containers exist
    await screen.findByTestId('kb-session-default');
    expect(container.querySelector('[data-split-id="kb-sessions"]')).toBeInTheDocument();
    expect(container.querySelector('[data-split-id="kb-docs"]')).toBeInTheDocument();

    // Open docs pane
    await user.click(screen.getByRole('button', { name: '文档管理' }));
    const docsPane = await screen.findByTestId('kb-docs-pane');
    expect(within(docsPane).getByTestId('kb-doc-selection-count')).toHaveTextContent('已选 2 / 2');

    // Filter docs by search
    await user.type(within(docsPane).getByLabelText('搜索文档'), '官网');
    expect(within(docsPane).queryByTestId('kb-doc-doc-1')).not.toBeInTheDocument();
    expect(within(docsPane).getByTestId('kb-doc-doc-2')).toBeInTheDocument();
    await user.clear(within(docsPane).getByLabelText('搜索文档'));

    // Uncheck doc-2 and save multi-select scope
    await user.click(within(docsPane).getByLabelText('选择文档 官网摘要'));
    expect(screen.getByTestId('kb-scope-pill')).toHaveTextContent('待保存：已选 1 篇');
    await user.click(within(docsPane).getByRole('button', { name: '保存范围' }));
    expect(screen.getByTestId('kb-scope-pill')).toHaveTextContent('检索：已选 1 篇');

    // Upload a new document
    const uploadInput = within(docsPane).getByLabelText('上传知识库文档') as HTMLInputElement;
    const file = new File(['hello world'], 'guide.txt', { type: 'text/plain' });
    fireEvent.change(uploadInput, { target: { files: [file] } });
    expect(await within(docsPane).findByTestId('kb-doc-doc-3')).toBeInTheDocument();

    // Refresh vector on doc-1
    await user.click(within(screen.getByTestId('kb-doc-doc-1')).getByRole('button', { name: '刷新向量' }));
    await waitFor(() => {
      expect(refreshedDocId).toBe('doc-1');
    });

    // Delete doc-2
    await user.click(within(screen.getByTestId('kb-doc-doc-2')).getByRole('button', { name: '删除' }));
    await waitFor(() => {
      expect(screen.queryByTestId('kb-doc-doc-2')).not.toBeInTheDocument();
    });
  });

  it('streams RAG Q&A with citations, supports export markdown, and aborts stream on stop', async () => {
    const user = userEvent.setup();
    const askBodies: Array<Record<string, unknown>> = [];
    let streamCount = 0;

    // Mock URL.createObjectURL / revokeObjectURL for export test
    const createObjectURL = vi.fn(() => 'blob:mock-md');
    const revokeObjectURL = vi.fn();
    Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, configurable: true });
    Object.defineProperty(URL, 'revokeObjectURL', { value: revokeObjectURL, configurable: true });
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || 'GET';
      if (url === '/kb' && method === 'GET') {
        return new Response(JSON.stringify([makeKb()]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/kb/kb-1/documents' && method === 'GET') {
        return new Response(JSON.stringify([makeDoc()]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url.includes('/conversations') && method === 'GET') {
        return new Response(JSON.stringify([]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url.includes('/messages') && method === 'GET') {
        return new Response(JSON.stringify([]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/kb/kb-1/ask/stream' && method === 'POST') {
        streamCount += 1;
        askBodies.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
        if (streamCount === 1) {
          const stream = createSseStream([
            'event: status\ndata: {"text":"正在检索文档…"}\n\n',
            'event: citations\ndata: {"citations":[{"index":1,"document_id":"doc-1","title":"架构设计.md","url":"","snippet":"核心模块划分","heading":"总览","used":true}]}\n\n',
            'event: delta\ndata: {"text":"核心结论：采用前后端分离架构 [1]。"}\n\n',
          ]);
          return new Response(stream, {
            status: 200,
            headers: { 'content-type': 'text/event-stream' },
          });
        }
        // Second call: wait until AbortSignal aborts
        return new Promise<Response>((_resolve, reject) => {
          const signal = init?.signal;
          if (signal) {
            signal.addEventListener('abort', () => {
              const abortErr = new Error('Aborted');
              abortErr.name = 'AbortError';
              reject(abortErr);
            });
          }
        });
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });

    renderKb();

    await screen.findByText('从一个问题开始');
    const textarea = screen.getByLabelText('输入问题');
    await user.type(textarea, '系统架构是什么？');
    await user.click(screen.getByRole('button', { name: '发送' }));

    // Answer & citations rendered
    expect(await screen.findByText(/采用前后端分离架构/)).toBeInTheDocument();
    expect(screen.getByTestId('kb-citations')).toHaveTextContent('来源 1');
    expect(askBodies[0]).toMatchObject({
      question: '系统架构是什么？',
      document_ids: ['doc-1'],
    });

    // Export markdown
    await user.click(screen.getByRole('button', { name: '导出 Markdown' }));
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:mock-md');

    // Trigger second stream & stop via AbortController
    await user.type(textarea, '再详细说明一下');
    await user.click(screen.getByRole('button', { name: '发送' }));
    const stopBtn = await screen.findByRole('button', { name: '停止生成' });
    await user.click(stopBtn);

    expect(await screen.findByText('已停止。')).toBeInTheDocument();
  });

  it('manages KB sessions (create new chat, switch, delete) and mobile back-to-sessions', async () => {
    const user = userEvent.setup();
    let conversations = [
      { id: 'c1', title: '第一次讨论', count: 2, updated_at: '2026-05-01T10:00:00Z' },
      { id: 'c2', title: '第二次讨论', count: 1, updated_at: '2026-05-02T10:00:00Z' },
    ];
    const deletedConvIds: string[] = [];

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || 'GET';
      if (url === '/kb' && method === 'GET') {
        return new Response(JSON.stringify([makeKb()]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/kb/kb-1/documents' && method === 'GET') {
        return new Response(JSON.stringify([makeDoc()]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url.startsWith('/kb/kb-1/conversations?') && method === 'GET') {
        return new Response(JSON.stringify(conversations), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/kb/kb-1/conversations/c2' && method === 'DELETE') {
        deletedConvIds.push('c2');
        conversations = conversations.filter((c) => c.id !== 'c2');
        return new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url.includes('/messages') && method === 'GET') {
        if (url.includes('conversation_id=c1')) {
          return new Response(
            JSON.stringify([
              {
                id: 'm1',
                kb_id: 'kb-1',
                question: '历史问题 1',
                answer: '历史回答 1',
                citations: [],
                conversation_id: 'c1',
                created_at: '2026-05-01T10:00:00Z',
              },
            ]),
            { status: 200, headers: { 'content-type': 'application/json' } },
          );
        }
        return new Response(JSON.stringify([]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });

    const { container } = renderKb();

    await screen.findByTestId('kb-session-c1');
    // Switch to c1 -> loads history
    await user.click(screen.getByText('第一次讨论'));
    expect(await screen.findByText('历史回答 1')).toBeInTheDocument();

    // Mobile back-to-sessions collapses outer right pane
    fireEvent.click(screen.getByLabelText('返回会话列表'));
    expect(container.querySelector('[data-split-id="kb-sessions"]')).not.toHaveClass('is-right-open');

    // New chat reopens right pane and clears chat
    await user.click(screen.getByRole('button', { name: '新建对话' }));
    expect(container.querySelector('[data-split-id="kb-sessions"]')).toHaveClass('is-right-open');
    expect(screen.getByText('从一个问题开始')).toBeInTheDocument();

    // Delete c2
    await user.click(screen.getByRole('button', { name: '删除会话 第二次讨论' }));
    await waitFor(() => {
      expect(deletedConvIds).toEqual(['c2']);
      expect(screen.queryByTestId('kb-session-c2')).not.toBeInTheDocument();
    });
  });
});
