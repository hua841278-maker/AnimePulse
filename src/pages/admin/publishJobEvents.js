const IDLE_MS = 35_000
const MAX_FRAME_CHARS = 128 * 1024
const terminal = new Set(['published', 'blocked', 'failed'])

// Native EventSource cannot send Authorization. Keep the same Bearer header
// as the status API while consuming its SSE wire format with fetch.
export async function streamPublishJob(url, headers, signal, onProgress) {
    let lastId = 0
    for (let attempt = 0; attempt < 2 && !signal.aborted; attempt += 1) {
        const connection = new AbortController()
        const disconnect = () => connection.abort()
        signal.addEventListener('abort', disconnect, { once: true })
        let timer
        let reader
        const resetTimeout = () => {
            window.clearTimeout(timer)
            timer = window.setTimeout(disconnect, IDLE_MS)
        }
        try {
            resetTimeout()
            const response = await fetch(url, {
                headers: {
                    ...headers, Accept: 'text/event-stream',
                    ...(lastId ? { 'Last-Event-ID': String(lastId) } : {}),
                },
                cache: 'no-store', signal: connection.signal,
            })
            if (!response.ok || !response.headers.get('Content-Type')?.startsWith('text/event-stream')
                    || !response.body) return false
            reader = response.body.getReader()
            const decoder = new TextDecoder()
            let buffer = ''
            while (!connection.signal.aborted) {
                const { value, done } = await reader.read()
                if (done || connection.signal.aborted) break
                resetTimeout()
                buffer += decoder.decode(value, { stream: true })
                if (buffer.length > MAX_FRAME_CHARS) return false
                let boundary
                while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
                    const packet = buffer.slice(0, boundary.index)
                    buffer = buffer.slice(boundary.index + boundary[0].length)
                    const lines = packet.split(/\r?\n/)
                    if (!lines.includes('event: progress')) continue
                    const id = Number(lines.find(line => line.startsWith('id: '))?.slice(4))
                    if (!Number.isInteger(id) || id <= lastId || id > 4) continue
                    const payload = JSON.parse(lines.find(line => line.startsWith('data: '))?.slice(6))
                    if (!(payload.state === 'queued' || payload.state === 'running'
                            || terminal.has(payload.state))) return false
                    lastId = id
                    onProgress(payload)
                    if (terminal.has(payload.state)) return true
                }
            }
        } catch {
            // A broken stream is not a failed publication. Try resume or poll.
        } finally {
            window.clearTimeout(timer)
            signal.removeEventListener('abort', disconnect)
            disconnect()
            if (reader) void reader.cancel().catch(() => {})
        }
        if (!lastId) break
    }
    return false
}
