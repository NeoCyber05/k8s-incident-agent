import React, { useCallback, useRef, useState } from 'react';
import { CircleCheck, LockKeyhole, Radar, RotateCw } from 'lucide-react';
import { AssistantTimeline } from './AssistantTimeline';
import { AgentActivity } from './AgentActivity';
import { ChatComposer } from './ChatComposer';
import { streamAssistant } from './api';
import { reduceAssistantEvent } from './reduceAssistantEvent';
import type { ActionTimelineItem, AssistantStreamEvent, TimelineItem } from './types';
import { toolLabel } from './toolPresentation';
import './assistant.css';

const SUGGESTIONS = [
  'Tìm các dịch vụ có mức sử dụng CPU lệch baseline nhiều nhất trong 2 giờ qua.',
  'Kiểm tra log lỗi mới nhất của checkout và payment.',
  'Có tín hiệu nào đang bất thường trong hệ thống không?',
];

function eventText(event: AssistantStreamEvent): string {
  const value = event.payload.message ?? event.payload.content;
  return typeof value === 'string' ? value : 'Phiên phân tích gặp lỗi.';
}

export const AssistantPage: React.FC = () => {
  const [input, setInput] = useState('');
  const [timeline, setTimeline] = useState<TimelineItem[]>([]);
  const [running, setRunning] = useState(false);
  const [activityPhase, setActivityPhase] = useState('Đang phân tích yêu cầu');
  const [error, setError] = useState<string | null>(null);
  const controllerRef = useRef<AbortController | null>(null);
  const orderRef = useRef(0);

  const nextSequence = () => {
    const sequence = orderRef.current;
    orderRef.current += 1;
    return sequence;
  };

  const append = (item: TimelineItem) => setTimeline((items) => [...items, item]);

  const handleActionUpdated = useCallback((updated: ActionTimelineItem) => {
    setTimeline((items) => items.map((item) => (
      item.kind === 'action' && item.id === updated.id
        ? { ...item, ...updated, sequence: item.sequence }
        : item
    )));
  }, []);

  const applyEvent = (event: AssistantStreamEvent) => {
    if (
      event.type === 'agent_message'
      || event.type === 'tool_started'
      || event.type === 'tool_completed'
      || event.type === 'action_proposed'
      || event.type === 'approval_resolved'
      || event.type === 'action_started'
      || event.type === 'action_completed'
      || event.type === 'verification_completed'
      || event.type === 'answer_started'
      || event.type === 'answer_delta'
      || event.type === 'error'
    ) {
      setTimeline((items) => reduceAssistantEvent(items, event));
    }
    switch (event.type) {
      case 'run_started':
        setActivityPhase('Đang phân tích yêu cầu');
        break;
      case 'agent_message':
        setActivityPhase('Đang chuẩn bị truy vấn dữ liệu');
        break;
      case 'tool_started':
        setActivityPhase(`Đang truy vấn ${toolLabel(String(event.payload.name ?? 'nguồn dữ liệu'))}`);
        break;
      case 'tool_completed':
        setActivityPhase('Đang đối chiếu kết quả');
        break;
      case 'action_proposed':
        setActivityPhase('Đang chờ phê duyệt hành động');
        break;
      case 'approval_resolved':
        setActivityPhase('Đã ghi nhận quyết định phê duyệt');
        break;
      case 'action_started':
        setActivityPhase('Đang thực thi hành động đã phê duyệt');
        break;
      case 'action_completed':
      case 'verification_completed':
        setActivityPhase('Đang đối chiếu kết quả hành động');
        break;
      case 'answer_started':
        setActivityPhase('Đang tổng hợp kết luận');
        break;
      case 'error':
        setError(eventText(event));
        setRunning(false);
        break;
      case 'run_completed':
        setRunning(false);
        break;
      default:
        break;
    }
  };

  const send = async () => {
    const message = input.trim();
    if (!message || running) return;
    const history = timeline
      .filter((item): item is Extract<TimelineItem, { kind: 'user' | 'agent' | 'answer' }> => item.kind === 'user' || item.kind === 'agent' || item.kind === 'answer')
      .map((item) => ({ role: item.kind === 'user' ? 'user' as const : 'assistant' as const, content: item.content }));
    append({ kind: 'user', sequence: nextSequence(), content: message });
    setInput('');
    setError(null);
    setRunning(true);
    setActivityPhase('Đang phân tích yêu cầu');
    const controller = new AbortController();
    controllerRef.current = controller;
    try {
      await streamAssistant(message, history, {
        onEvent: applyEvent,
        onError: (streamError) => setError(streamError.message),
      }, controller.signal);
    } catch (streamError) {
      if (!controller.signal.aborted) {
        const messageText = streamError instanceof Error ? streamError.message : 'Không thể kết nối tới dịch vụ phân tích.';
        setError(messageText);
        append({ kind: 'error', sequence: nextSequence(), content: messageText });
      }
    } finally {
      if (controllerRef.current === controller) controllerRef.current = null;
      setRunning(false);
    }
  };

  return (
    <div className="assistant-page">
      <header className="assistant-header">
        <div className="assistant-title-lockup">
          <span className="assistant-header-icon"><Radar size={17} /></span>
          <div>
            <p className="assistant-eyebrow">Metrics · Logs · Runbooks</p>
            <h1>Phân tích vận hành</h1>
            <p className="assistant-header-description">Điều tra tín hiệu hệ thống dựa trên dữ liệu quan sát được.</p>
          </div>
        </div>
        <div className="assistant-header-meta">
          <span className="assistant-capability"><LockKeyhole size={12} /> Có kiểm soát phê duyệt</span>
          <span className="assistant-capability"><CircleCheck size={12} /> Sẵn sàng</span>
        </div>
      </header>

      <main className="assistant-chat-scroll">
        {timeline.length === 0 ? (
          <section className="assistant-empty-state" aria-label="Bắt đầu phiên điều tra">
            <span className="assistant-empty-mark"><Radar size={22} /></span>
            <p className="assistant-eyebrow">Điều tra dựa trên dữ liệu</p>
            <h2>Bắt đầu một phiên điều tra.</h2>
            <p>Mô tả tín hiệu cần kiểm tra. Trợ lý sẽ nêu hướng phân tích, truy vấn nguồn dữ liệu phù hợp và trình bày kết luận theo đúng thứ tự thực thi.</p>
            <div className="assistant-suggestions">
              {SUGGESTIONS.map((suggestion) => (
                <button type="button" key={suggestion} onClick={() => setInput(suggestion)}>{suggestion}<RotateCw size={13} /></button>
              ))}
            </div>
          </section>
        ) : (
          <div className="assistant-conversation">
            <AssistantTimeline items={timeline} onActionUpdated={handleActionUpdated} />
            {running ? <AgentActivity phase={activityPhase} /> : null}
          </div>
        )}
      </main>

      {error ? <div className="assistant-error-banner" role="alert">{error}</div> : null}
      <ChatComposer
        value={input}
        disabled={false}
        running={running}
        onChange={setInput}
        onSubmit={() => void send()}
        onCancel={() => controllerRef.current?.abort()}
      />
    </div>
  );
};
