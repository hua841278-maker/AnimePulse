import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import ManageArticles from './ManageArticles'

vi.mock('../../context/AuthContext', () => {
    const getAuthHeaders = () => ({ Authorization: 'Bearer test' })
    return { useAuth: () => ({ getAuthHeaders }) }
})

afterEach(() => {
    window.sessionStorage.clear()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
})

it('submits a draft and displays the queued job result', async () => {
    const resultAlert = vi.spyOn(window, 'alert').mockImplementation(() => {})
    const request = vi.fn(async (url) => {
        if (url.endsWith('/api/publish/test-draft')) {
            return Response.json({ job_id: 'publish-id' }, { status: 202 })
        }
        if (url.endsWith('/api/admin/publish-jobs/publish-id')) {
            return Response.json({ state: 'blocked', message: '审核拒绝示例' })
        }
        if (url.endsWith('/api/drafts')) {
            return Response.json({ success: true, drafts: [{ slug: 'test-draft', title: 'Test draft' }] })
        }
        return Response.json({ success: true, articles: [] })
    })
    vi.stubGlobal('fetch', request)

    render(<ManageArticles />)
    fireEvent.click(screen.getByRole('button', { name: '草稿箱' }))
    fireEvent.click(await screen.findByRole('button', { name: '发布' }))
    await waitFor(() => expect(resultAlert).toHaveBeenCalledWith('审核拒绝示例'))
    expect(request).toHaveBeenCalledWith(expect.stringContaining('/api/admin/publish-jobs/publish-id'),
        expect.objectContaining({ cache: 'no-store' }))
})

it('recovers a pending publication after the page is reopened', async () => {
    window.sessionStorage.setItem('animepulse:pending-publish-jobs', JSON.stringify({ draft: 'saved-id' }))
    const resultAlert = vi.spyOn(window, 'alert').mockImplementation(() => {})
    const request = vi.fn(async (url) => url.endsWith('/api/admin/publish-jobs/saved-id')
        ? Response.json({ state: 'published' })
        : Response.json({ success: true, articles: [] }))
    vi.stubGlobal('fetch', request)

    render(<ManageArticles />)
    await waitFor(() => expect(resultAlert).toHaveBeenCalledWith('发布成功！'))
    await waitFor(() => expect(window.sessionStorage.getItem('animepulse:pending-publish-jobs')).toBe('{}'))
})

function sse(...chunks) {
    return new Response(new ReadableStream({
        start(controller) {
            for (const chunk of chunks) controller.enqueue(new TextEncoder().encode(chunk))
            controller.close()
        },
    }), { headers: { 'Content-Type': 'text/event-stream' } })
}

it('streams progress using the admin bearer header and resumes after disconnect', async () => {
    window.sessionStorage.setItem('animepulse:pending-publish-jobs', JSON.stringify({ draft: 'saved-id' }))
    const resultAlert = vi.spyOn(window, 'alert').mockImplementation(() => {})
    const progress = vi.fn()
        .mockImplementationOnce(() => sse('id: 2\nevent: progress\nda',
            'ta: {"state":"running","phase":"reviewing"}\n\n'))
        .mockImplementationOnce(() => sse(': heartbeat\n\n',
            'id: 3\nevent: progress\ndata: {"state":"running","phase":"quality_gate"}\n\n',
            'id: 4\nevent: progress\ndata: {"state":"published","phase":"published"}\n\n'))
    const request = vi.fn(async (url, options) => url.endsWith('/events')
        ? progress(options)
        : Response.json({ success: true, articles: [] }))
    vi.stubGlobal('fetch', request)

    render(<ManageArticles />)
    await waitFor(() => expect(resultAlert).toHaveBeenCalledExactlyOnceWith('发布成功！'))
    expect(progress).toHaveBeenNthCalledWith(1, expect.objectContaining({
        headers: { Authorization: 'Bearer test', Accept: 'text/event-stream' },
    }))
    expect(progress).toHaveBeenNthCalledWith(2, expect.objectContaining({
        headers: { Authorization: 'Bearer test', Accept: 'text/event-stream', 'Last-Event-ID': '2' },
    }))
    expect(request.mock.calls.some(([url]) => url.endsWith('/publish-jobs/saved-id'))).toBe(false)
})

it('shows the live quality gate before the publication result', async () => {
    const resultAlert = vi.spyOn(window, 'alert').mockImplementation(() => {})
    let writer
    const request = vi.fn(async (url) => {
        if (url.endsWith('/events')) {
            return new Response(new ReadableStream({ start(controller) { writer = controller } }),
                { headers: { 'Content-Type': 'text/event-stream' } })
        }
        if (url.endsWith('/api/publish/test-draft')) return Response.json({ job_id: 'live-id' }, { status: 202 })
        if (url.endsWith('/api/drafts')) {
            return Response.json({ success: true, drafts: [{ slug: 'test-draft', title: 'Test draft' }] })
        }
        return Response.json({ success: true, articles: [] })
    })
    vi.stubGlobal('fetch', request)

    render(<ManageArticles />)
    fireEvent.click(screen.getByRole('button', { name: '草稿箱' }))
    fireEvent.click(await screen.findByRole('button', { name: '发布' }))
    await waitFor(() => expect(writer).toBeDefined())
    const put = (id, state, phase) => writer.enqueue(new TextEncoder().encode(
        `id: ${id}\nevent: progress\ndata: ${JSON.stringify({ state, phase })}\n\n`))
    put(3, 'running', 'quality_gate')
    expect(await screen.findByRole('button', { name: '发布检查中' })).toBeDisabled()
    expect(resultAlert).not.toHaveBeenCalled()
    put(4, 'published', 'published')
    writer.close()
    await waitFor(() => expect(resultAlert).toHaveBeenCalledExactlyOnceWith('发布成功！'))
})
