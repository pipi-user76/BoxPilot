import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { setUnauthorizedHandler } from '../api';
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

function createSseStream(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream<Uint8Array>({
    start(controller) {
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
      <Routes>
        <Route path="/kb.html" element={<KbPage />} />
        <Route path="/login.html" element={<div data-testid="login-redirect">Login Page</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('KbPage', () => {
  afterEach(() => {
    setUnauthorizedHandler(null);
    vi.restoreAllMocks();
  });

  it('renders dual SplitPane layout, manages KB modals/docs/multi-select scope, and guards Escape when modal is open', async () => {
    const user = userEvent.setup();
    let bases: KnowledgeBaseRecord[] = [makeKb()];
    let docs: KbDocumentSummary[] = [
      makeDoc({ id: 'doc-1', title: '架构设计.md', kind: 'text' }),
      makeDoc({ id: 'doc-2', title: '官网摘要', kind: 'web_digest' }),
    ];
    let refreshedDocId = '';
    let renamedKbName = '';
    let deletedKbId = '';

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
      if (url === '/kb/kb-2' && method === 'PATCH') {
        const body = JSON.parse(String(init?.body)) as { name: string };
        renamedKbName = body.name;
        bases = bases.map((b) => (b.id === 'kb-2' ? { ...b, name: body.name } : b));
        return new Response(JSON.stringify(bases.find((b) => b.id === 'kb-2')), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/kb/kb-2' && method === 'DELETE') {
        deletedKbId = 'kb-2';
        bases = bases.filter((b) => b.id !== 'kb-2');
        return new Response(null, { status: 204 });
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
      if (url === '/kb/defaults' && method === 'GET') {
        return new Response(JSON.stringify({ kb_ids: [] }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url.endsWith('/topics') && method === 'GET') {
        return new Response(JSON.stringify([]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });

    const { container } = renderKb();

    await screen.findByTestId('kb-session-default');
    expect(container.querySelector('[data-split-id="kb-sessions"]')).toBeInTheDocument();
    expect(container.querySelector('[data-split-id="kb-docs"]')).toBeInTheDocument();

    // Open docs pane
    await user.click(screen.getByRole('button', { name: '文档管理' }));
    const docsPane = await screen.findByTestId('kb-docs-pane');
    expect(within(docsPane).getByTestId('kb-doc-selection-count')).toHaveTextContent('已选 2 / 2');

    // Open Create KB modal while docs pane is open -> Escape closes modal WITHOUT closing docs pane
    await user.click(screen.getByRole('button', { name: '新建知识库' }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(screen.getByTestId('kb-docs-pane')).toBeInTheDocument();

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

    // Upload, refresh vector, delete doc
    const uploadInput = within(docsPane).getByLabelText('上传知识库文档') as HTMLInputElement;
    fireEvent.change(uploadInput, {
      target: { files: [new File(['hello world'], 'guide.txt', { type: 'text/plain' })] },
    });
    expect(await within(docsPane).findByTestId('kb-doc-doc-3')).toBeInTheDocument();

    await user.click(within(screen.getByTestId('kb-doc-doc-1')).getByRole('button', { name: '刷新向量' }));
    await waitFor(() => expect(refreshedDocId).toBe('doc-1'));

    await user.click(within(screen.getByTestId('kb-doc-doc-2')).getByRole('button', { name: '删除' }));
    await waitFor(() => expect(screen.queryByTestId('kb-doc-doc-2')).not.toBeInTheDocument());

    // Create, rename, and delete a KB via modals
    await user.click(screen.getByRole('button', { name: '新建知识库' }));
    await user.type(screen.getByLabelText('名称'), '新知识库');
    await user.click(screen.getByRole('button', { name: '创建' }));
    await waitFor(() => {
      expect((screen.getByLabelText('选择知识库') as HTMLSelectElement).value).toBe('kb-2');
    });

    await user.click(screen.getByRole('button', { name: '重命名' }));
    const renameInput = screen.getByLabelText('新名称');
    await user.clear(renameInput);
    await user.type(renameInput, '改名知识库');
    await user.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() => expect(renamedKbName).toBe('改名知识库'));

    await user.click(screen.getByRole('button', { name: '删除知识库' }));
    await user.click(screen.getByRole('button', { name: '确认删除' }));
    await waitFor(() => expect(deletedKbId).toBe('kb-2'));
  });

  it('sends document_ids: [] when all docs selected, applies SSE done citation.used dimming, exports md, and aborts on stop', async () => {
    const user = userEvent.setup();
    const askBodies: Array<Record<string, unknown>> = [];
    let streamCount = 0;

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
        return new Response(
          JSON.stringify([
            makeDoc({ id: 'doc-1', title: '架构设计.md' }),
            makeDoc({ id: 'doc-2', title: '未引用文档.md' }),
          ]),
          { status: 200, headers: { 'content-type': 'application/json' } },
        );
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
            'event: citations\ndata: {"citations":[{"index":1,"document_id":"doc-1","title":"架构设计.md","url":"","snippet":"核心模块划分","heading":"总览","used":true},{"index":2,"document_id":"doc-2","title":"未引用文档.md","url":"","snippet":"无关片段","heading":"","used":true}]}\n\n',
            'event: delta\ndata: {"text":"核心结论：采用前后端分离架构 [1]。"}\n\n',
            'event: done\ndata: {"message_id":"m1","answer":"核心结论：采用前后端分离架构 [1]。","citations":[{"index":1,"document_id":"doc-1","title":"架构设计.md","url":"","snippet":"核心模块划分","heading":"总览","used":true},{"index":2,"document_id":"doc-2","title":"未引用文档.md","url":"","snippet":"无关片段","heading":"","used":false}]}\n\n',
          ]);
          return new Response(stream, {
            status: 200,
            headers: { 'content-type': 'text/event-stream' },
          });
        }
        return new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => {
            const abortErr = new Error('Aborted');
            abortErr.name = 'AbortError';
            reject(abortErr);
          });
        });
      }
      if (url === '/kb/defaults' && method === 'GET') {
        return new Response(JSON.stringify({ kb_ids: [] }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url.endsWith('/topics') && method === 'GET') {
        return new Response(JSON.stringify([]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });

    renderKb();

    await screen.findByText('从一个问题开始');
    const textarea = screen.getByLabelText('输入问题');
    await user.type(textarea, '系统架构是什么？');
    await user.click(screen.getByRole('button', { name: '发送' }));

    expect(await screen.findByText(/采用前后端分离架构/)).toBeInTheDocument();
    // All docs selected -> sends document_ids: [] (avoids 50-item backend limit)
    expect(askBodies[0]).toMatchObject({
      question: '系统架构是什么？',
      document_ids: [],
    });

    // event: done updated citation 2 to used: false -> li has is-unused class
    const citationsEl = screen.getByTestId('kb-citations');
    expect(citationsEl).toHaveTextContent('来源 2');
    const citationItems = citationsEl.querySelectorAll('li');
    expect(citationItems[0]).not.toHaveClass('is-unused');
    expect(citationItems[1]).toHaveClass('is-unused');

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

  it('handles SSE error events, FastAPI 422 detail.message, HTTP 401 redirect, and >50 partial doc guard', async () => {
    const user = userEvent.setup();
    let askAttempt = 0;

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
        askAttempt += 1;
        if (askAttempt === 1) {
          return new Response(
            createSseStream(['event: error\ndata: {"code":"LLM_DOWN","message":"大模型服务暂不可用"}\n\n']),
            { status: 200, headers: { 'content-type': 'text/event-stream' } },
          );
        }
        if (askAttempt === 2) {
          return new Response(
            JSON.stringify({ detail: { code: 'VALIDATION_ERROR', message: '检索文档数量超出上限' } }),
            { status: 422, headers: { 'content-type': 'application/json' } },
          );
        }
        return new Response(
          JSON.stringify({ detail: { code: 'UNAUTHORIZED', message: '请先登录' } }),
          { status: 401, headers: { 'content-type': 'application/json' } },
        );
      }
      if (url === '/kb/defaults' && method === 'GET') {
        return new Response(JSON.stringify({ kb_ids: [] }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url.endsWith('/topics') && method === 'GET') {
        return new Response(JSON.stringify([]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });

    renderKb();
    await screen.findByText('从一个问题开始');
    const textarea = screen.getByLabelText('输入问题');

    // 1. SSE error event
    await user.type(textarea, '问题一');
    await user.click(screen.getByRole('button', { name: '发送' }));
    expect(await screen.findByText(/大模型服务暂不可用/)).toBeInTheDocument();

    // 2. HTTP 422 FastAPI detail.message
    await user.type(textarea, '问题二');
    await user.click(screen.getByRole('button', { name: '发送' }));
    expect(await screen.findByText(/检索文档数量超出上限/)).toBeInTheDocument();

    // 3. HTTP 401 triggers shared unauthorizedHandler and redirects to /login.html
    const onUnauthorized = vi.fn();
    setUnauthorizedHandler(onUnauthorized);
    await user.type(textarea, '问题三');
    await user.click(screen.getByRole('button', { name: '发送' }));
    expect(await screen.findByTestId('login-redirect')).toBeInTheDocument();
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it('manages sessions (rename commit + Escape cancel, delete), aborts stream on conversation switch, and supports mobile back', async () => {
    const user = userEvent.setup();
    let conversations = [
      { id: 'c1', title: '第一次讨论', count: 2, updated_at: '2026-05-01T10:00:00Z' },
      { id: 'c2', title: '第二次讨论', count: 1, updated_at: '2026-05-02T10:00:00Z' },
    ];
    const deletedConvIds: string[] = [];
    const renamedCalls: Array<{ id: string; title: string }> = [];
    let abortedOnSwitch = false;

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
      if (url === '/kb/kb-1/conversations/c1' && method === 'PATCH') {
        const body = JSON.parse(String(init?.body)) as { title: string };
        renamedCalls.push({ id: 'c1', title: body.title });
        conversations = conversations.map((c) => (c.id === 'c1' ? { ...c, title: body.title } : c));
        return new Response(JSON.stringify({ ok: true }), {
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
      if (url === '/kb/kb-1/ask/stream' && method === 'POST') {
        return new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => {
            abortedOnSwitch = true;
            const err = new Error('Aborted');
            err.name = 'AbortError';
            reject(err);
          });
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
      if (url === '/kb/defaults' && method === 'GET') {
        return new Response(JSON.stringify({ kb_ids: [] }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url.endsWith('/topics') && method === 'GET') {
        return new Response(JSON.stringify([]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });

    const { container } = renderKb();

    await screen.findByTestId('kb-session-c1');

    // Start a streaming request in default chat, then switch to c1 -> must abort cleanly without leaking
    await user.type(screen.getByLabelText('输入问题'), '流式测试问题');
    await user.click(screen.getByRole('button', { name: '发送' }));
    await screen.findByRole('button', { name: '停止生成' });

    await user.click(screen.getByText('第一次讨论'));
    expect(await screen.findByText('历史回答 1')).toBeInTheDocument();
    expect(abortedOnSwitch).toBe(true);
    expect(screen.queryByText('已停止。')).not.toBeInTheDocument();

    // Inline rename cancel via Escape does not call PATCH
    await user.click(screen.getByRole('button', { name: '重命名会话 第一次讨论' }));
    const inlineInput = screen.getByLabelText('会话名称');
    await user.type(inlineInput, '被取消的标题');
    fireEvent.keyDown(inlineInput, { key: 'Escape' });
    expect(renamedCalls).toEqual([]);

    // Inline rename commit via Enter calls PATCH
    await user.click(screen.getByRole('button', { name: '重命名会话 第一次讨论' }));
    const inlineInput2 = screen.getByLabelText('会话名称');
    await user.clear(inlineInput2);
    await user.type(inlineInput2, '核心讨论{enter}');
    await waitFor(() => {
      expect(renamedCalls).toEqual([{ id: 'c1', title: '核心讨论' }]);
    });

    // Mobile back-to-sessions collapses outer right pane
    fireEvent.click(screen.getByLabelText('返回会话列表'));
    expect(container.querySelector('[data-split-id="kb-sessions"]')).not.toHaveClass('is-right-open');

    // New chat reopens right pane
    await user.click(screen.getByRole('button', { name: '新建对话' }));
    expect(container.querySelector('[data-split-id="kb-sessions"]')).toHaveClass('is-right-open');
    expect(screen.getByText('从一个问题开始')).toBeInTheDocument();

    // Delete c2 requires modal confirmation
    await user.click(screen.getByRole('button', { name: '删除会话 第二次讨论' }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(deletedConvIds).toEqual([]);
    await user.click(screen.getByRole('button', { name: '取消' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(deletedConvIds).toEqual([]);

    await user.click(screen.getByRole('button', { name: '删除会话 第二次讨论' }));
    await user.click(screen.getByRole('button', { name: '确认删除' }));
    await waitFor(() => {
      expect(deletedConvIds).toEqual(['c2']);
      expect(screen.queryByTestId('kb-session-c2')).not.toBeInTheDocument();
    });
  });

  it('guards partial document selection exceeding 50 documents without calling /ask/stream', async () => {
    const user = userEvent.setup();
    const manyDocs = Array.from({ length: 52 }, (_, i) =>
      makeDoc({ id: `doc-${i + 1}`, title: `文档-${i + 1}.md` }),
    );
    let askCalled = false;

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
        return new Response(JSON.stringify(manyDocs), {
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
        askCalled = true;
        return new Response(null, { status: 422 });
      }
      if (url === '/kb/defaults' && method === 'GET') {
        return new Response(JSON.stringify({ kb_ids: [] }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url.endsWith('/topics') && method === 'GET') {
        return new Response(JSON.stringify([]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });

    renderKb();
    await screen.findByText('从一个问题开始');

    // Open docs pane, uncheck 1 of 52 docs -> 51 selected (partial > 50)
    await user.click(screen.getByRole('button', { name: '文档管理' }));
    const docsPane = await screen.findByTestId('kb-docs-pane');
    await user.click(within(docsPane).getByLabelText('选择文档 文档-52.md'));
    await user.click(within(docsPane).getByRole('button', { name: '保存范围' }));

    await user.type(screen.getByLabelText('输入问题'), '测试超过50篇');
    await user.click(screen.getByRole('button', { name: '发送' }));

    expect(await screen.findByTestId('kb-hint')).toHaveTextContent('最多选择 50 篇文档');
    expect(askCalled).toBe(false);
  });
});
