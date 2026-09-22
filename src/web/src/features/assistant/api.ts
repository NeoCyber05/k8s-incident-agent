import type {
  AssistantHistoryMessage,
  AssistantStreamEvent,
  StreamCallbacks,
} from './types';

export function parseFrame(raw: string): AssistantStreamEvent | null {
  let eventType = '';
  const dataLines: string[] = [];
  for (const line of raw.split(/\r?\n/)) {
    if (!line || line.startsWith(':')) continue;
    if (line.startsWith('event:')) eventType = line.slice(6).trim();
    if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
  }
  if (!eventType || dataLines.length === 0) return null;
  const payload = JSON.parse(dataLines.join('\n')) as AssistantStreamEvent;
  return { ...payload, type: eventType as AssistantStreamEvent['type'] };
}

export interface StreamAssistantPayload {
  message: string;
  history: AssistantHistoryMessage[];
  target_id: string;
}

export async function streamAssistant(
  first: string | StreamAssistantPayload,
  second: AssistantHistoryMessage[] | StreamCallbacks,
  third?: StreamCallbacks | AbortSignal,
  fourth?: AbortSignal,
  fifth?: string,
): Promise<void> {
  let message: string;
  let history: AssistantHistoryMessage[];
  let callbacks: StreamCallbacks;
  let signal: AbortSignal | undefined;
  let targetId: string | undefined;

  if (typeof first === 'object' && first !== null) {
    message = first.message;
    history = first.history;
    targetId = first.target_id;
    callbacks = second as StreamCallbacks;
    signal = third as AbortSignal | undefined;
  } else {
    message = first;
    history = second as AssistantHistoryMessage[];
    callbacks = third as StreamCallbacks;
    signal = fourth;
    targetId = fifth;
  }

  const response = await fetch('/api/v1/chat/stream', {
    method: 'POST',
    headers: { Accept: 'text/event-stream', 'Content-Type': 'application/json' },
    body: JSON.stringify({ message, history, target_id: targetId }),
    signal,
  });

  if (!response.ok || !response.body) {
    let detail = `Chat request failed (${response.status})`;
    try {
      const body = (await response.json()) as { detail?: string; title?: string };
      detail = body.detail || body.title || detail;
    } catch {
      // Keep the HTTP status when the server did not return JSON.
    }
    throw new Error(detail);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  const dispatch = (frame: string) => {
    if (!frame.trim()) return;
    try {
      const event = parseFrame(frame);
      if (event) callbacks.onEvent(event);
    } catch (error) {
      const protocolError = error instanceof Error ? error : new Error('Invalid chat stream event');
      callbacks.onError?.(protocolError);
      throw protocolError;
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let separator = buffer.search(/\r?\n\r?\n/);
      while (separator >= 0) {
        const frame = buffer.slice(0, separator);
        const separatorMatch = buffer.slice(separator).match(/^\r?\n\r?\n/);
        buffer = buffer.slice(separator + (separatorMatch?.[0].length ?? 2));
        dispatch(frame);
        separator = buffer.search(/\r?\n\r?\n/);
      }
    }
    buffer += decoder.decode();
    dispatch(buffer);
  } finally {
    reader.releaseLock();
  }
}

export const chatApi = {
  streamChat: streamAssistant,
};
