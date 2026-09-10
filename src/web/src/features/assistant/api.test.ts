import { afterEach, describe, expect, it, vi } from 'vitest';
import { streamAssistant } from './api';

function streamOf(chunks: string[]) {
  const encoder = new TextEncoder();
  return new ReadableStream<Uint8Array>({
    start(controller) {
      chunks.forEach((chunk) => controller.enqueue(encoder.encode(chunk)));
      controller.close();
    },
  });
}

describe('assistant stream parser', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('parses frames split across fetch chunks and preserves event order', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(streamOf([
      'event: agent_message\ndata: {"run_id":"r","sequence":1,"timestamp":"now","payload":{"content":"Mình sẽ kiểm tra"}}',
      '\n\nevent: tool_started\ndata: {"run_id":"r","sequence":2,"timestamp":"now","payload":{"tool_call_id":"c1","name":"query_prometheus"}}\n\n',
    ]), { status: 200, headers: { 'Content-Type': 'text/event-stream' } })));

    const received: number[] = [];
    await streamAssistant('Kiểm tra CPU', [], { onEvent: (event) => received.push(event.sequence) });
    expect(received).toEqual([1, 2]);
  });

  it('surfaces non-success HTTP responses', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: 'LLM unavailable' }), {
      status: 503,
      headers: { 'Content-Type': 'application/json' },
    })));
    await expect(streamAssistant('Kiểm tra CPU', [], { onEvent: vi.fn() })).rejects.toThrow('LLM unavailable');
  });
});
