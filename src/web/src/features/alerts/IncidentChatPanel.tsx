import type { SessionEventItem } from '../assistant/sessionTypes';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { Bot, ExternalLink, MessageSquare } from 'lucide-react';
import type { AlertIncidentSummary } from '../../api/types';
import { AssistantTimeline } from '../assistant/AssistantTimeline';
import { AgentActivity } from '../assistant/AgentActivity';
import { ChatComposer } from '../assistant/ChatComposer';
import type { QuickPrompt } from '../assistant/ChatComposer';
import { KnownServicesContext } from '../assistant/serviceMentions';
import { fetchSessionEvents, streamSession } from '../assistant/sessionApi';
import { mergeSessionTimeline } from '../assistant/mergeSessionTimeline';
import type {
  ActionTimelineItem,
  AssistantStreamEvent,
  TimelineItem,
} from '../assistant/types';
import { toolLabel } from '../assistant/toolPresentation';

export interface ChatDraft {
  text: string;
  nonce: number;
}

export interface IncidentChatPanelProps {
  incident: AlertIncidentSummary;
  /** Prefills the composer, e.g. from "Hỏi Agent" in the investigation drawer. */
  draft?: ChatDraft | null;
  /** True while the RCA run is still collecting or analyzing. */
  analysisRunning?: boolean;
  /** Service names rendered as chips inside agent answers. */
  services?: string[];
}

const QUICK_PROMPTS: QuickPrompt[] = [
  { label: 'Giải thích kết luận', prompt: 'Giải thích ngắn gọn nguyên nhân gốc và chứng cứ quan trọng nhất.' },
  { label: 'Giả thuyết bị loại', prompt: 'Những giả thuyết nào đã bị loại bỏ và vì sao?' },
  { label: 'Khắc phục an toàn', prompt: 'Đề xuất trình tự khắc phục an toàn, kèm cách kiểm chứng sau mỗi bước.' },
];

export const IncidentChatPanel: React.FC<IncidentChatPanelProps> = ({
  incident,
  draft,
  analysisRunning = false,
  services = [],
}) => {
  const queryClient = useQueryClient();
  const [input, setInput] = useState('');
  const [timeline, setTimeline] = useState<TimelineItem[]>([]);
  const [running, setRunning] = useState(false);
  const [activityPhase, setActivityPhase] = useState('Đang phân tích yêu cầu');
  const [error, setError] = useState<string | null>(null);
  const controllerRef = useRef<AbortController | null>(null);
  const orderRef = useRef(0);
  const streamedEventsRef = useRef<AssistantStreamEvent[]>([]);
  const persistedEventsRef = useRef<SessionEventItem[]>([]);
  const servicesKey = services.join('|');
  const knownServices = useMemo(() => new Set(services.filter(Boolean)), [servicesKey]);

  useEffect(() => {
    if (draft?.text) setInput(draft.text);
  }, [draft]);

  const [secondsRemaining, setSecondsRemaining] = useState<number>(() => {
    if (!incident.recovery_close_after) return 600;
    const diff = Math.floor((new Date(incident.recovery_close_after).getTime() - Date.now()) / 1000);
    return Math.max(0, diff);
  });

  useEffect(() => {
    if (incident.status !== 'RECOVERY_PENDING' || !incident.recovery_close_after) return;
    const updateCountdown = () => {
      const diff = Math.floor((new Date(incident.recovery_close_after!).getTime() - Date.now()) / 1000);
      setSecondsRemaining(Math.max(0, diff));
    };
    updateCountdown();
    const interval = setInterval(updateCountdown, 1000);
    return () => clearInterval(interval);
  }, [incident.status, incident.recovery_close_after]);

  const { data: serverEvents } = useQuery({
    queryKey: ['chat-sessions', 'events', incident.session_id],
    queryFn: () => fetchSessionEvents(incident.session_id),
    enabled: Boolean(incident.session_id),
    refetchInterval: 3_000,
  });

  useEffect(() => {
    streamedEventsRef.current = [];
    persistedEventsRef.current = [];
    setTimeline([]);
    orderRef.current = 0;
  }, [incident.session_id]);

  useEffect(() => {
    if (!serverEvents) return;
    persistedEventsRef.current = serverEvents;
    setTimeline((items) => mergeSessionTimeline(items, serverEvents, streamedEventsRef.current));
    orderRef.current = Math.max(orderRef.current, ...serverEvents.map((event) => event.sequence + 1));
  }, [serverEvents, incident.session_id]);

  const nextSequence = () => {
    const sequence = orderRef.current;
    orderRef.current += 1;
    return sequence;
  };

  const append = (item: TimelineItem) => setTimeline((items) => [...items, item]);

  const handleActionUpdated = useCallback((updated: ActionTimelineItem) => {
    setTimeline((items) =>
      items.map((item) =>
        item.kind === 'action' && item.id === updated.id
          ? { ...item, ...updated, sequence: item.sequence }
          : item,
      ),
    );
  }, []);

  const applyEvent = (event: AssistantStreamEvent) => {
    streamedEventsRef.current.push(event);
    if (
      event.type === 'agent_message' ||
      event.type === 'tool_started' ||
      event.type === 'tool_completed' ||
      event.type === 'action_proposed' ||
      event.type === 'approval_resolved' ||
      event.type === 'action_started' ||
      event.type === 'action_completed' ||
      event.type === 'verification_completed' ||
      event.type === 'answer_started' ||
      event.type === 'answer_delta' ||
      event.type === 'error'
    ) {
      setTimeline((items) => mergeSessionTimeline(items, persistedEventsRef.current, streamedEventsRef.current));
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
        setError(String(event.payload.message ?? event.payload.content ?? 'Lỗi phân tích'));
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
    if (!message || running || incident.status === 'CLOSED') return;

    append({
      kind: 'user',
      sequence: nextSequence(),
      content: message,
      actor: { source: 'WEB', actor_id: 'web-operator' },
    });
    setInput('');
    setError(null);
    setRunning(true);
    setActivityPhase('Đang phân tích yêu cầu');

    const controller = new AbortController();
    controllerRef.current = controller;

    try {
      await streamSession(
        incident.session_id,
        message,
        {
          onEvent: applyEvent,
          onError: (streamError) => setError(streamError.message),
        },
        controller.signal,
      );
      queryClient.invalidateQueries({ queryKey: ['chat-sessions', 'events', incident.session_id] });
    } catch (streamError) {
      if (!controller.signal.aborted) {
        const messageText =
          streamError instanceof Error ? streamError.message : 'Không thể gửi tin nhắn tới phiên sự cố.';
        setError(messageText);
        append({ kind: 'error', sequence: nextSequence(), content: messageText });
      }
    } finally {
      if (controllerRef.current === controller) controllerRef.current = null;
      setRunning(false);
    }
  };

  const isClosed = incident.status === 'CLOSED';

  return (
    <section className="panel incident-chat-panel" role="region" aria-label="Thảo luận sự cố">
      <div className="panel-header incident-chat-header">
        <div className="panel-title">
          <MessageSquare size={16} />
          <h3 id="incident-chat-title">Thảo luận sự cố</h3>
        </div>
        <div className="incident-chat-header-actions">
          {incident.status === 'RECOVERY_PENDING' && (
            <span className="incident-recovery-countdown" data-testid="recovery-countdown">
              Tự động đóng sau {secondsRemaining}s
            </span>
          )}
          {isClosed && (
            <span className="incident-closed-tag">Biên bản xử lý sự cố</span>
          )}
          <Link
            to={`/assistant/${incident.session_id}`}
            className="incident-chat-fullscreen-link"
            aria-label="Mở toàn màn hình"
          >
            <span>Mở toàn màn hình</span>
            <ExternalLink size={12} />
          </Link>
        </div>
      </div>

      <div className="incident-chat-body">
        <div className="incident-chat-scroll">
          {timeline.length === 0 ? (
            <div className="incident-chat-empty">
              <span className="incident-chat-empty-avatar" aria-hidden="true">
                <Bot size={18} strokeWidth={1.8} />
              </span>
              <div>
                <p>
                  {analysisRunning
                    ? 'Tôi đang điều tra các giả thuyết… Bạn cần hỗ trợ gì trong lúc chờ?'
                    : 'Chưa có trao đổi nào cho sự cố này.'}
                </p>
                <p className="incident-chat-empty-sub">
                  Hỏi về giả thuyết, chứng cứ hoặc bước khắc phục — hoặc phối hợp xử lý trực tiếp tại đây.
                </p>
              </div>
            </div>
          ) : (
            <div className="incident-chat-timeline-container">
              <KnownServicesContext.Provider value={knownServices}>
                <AssistantTimeline items={timeline} onActionUpdated={handleActionUpdated} />
              </KnownServicesContext.Provider>
              {running ? <AgentActivity phase={activityPhase} /> : null}
            </div>
          )}
        </div>

        {error ? <div className="assistant-error-banner" role="alert">{error}</div> : null}

        <div className="incident-chat-composer-wrap">
          <ChatComposer
            value={input}
            disabled={isClosed}
            running={running}
            onChange={setInput}
            onSubmit={() => void send()}
            onCancel={() => controllerRef.current?.abort()}
            placeholder="Hỏi Agent về sự cố này…"
            quickPrompts={isClosed ? [] : QUICK_PROMPTS}
            autoFocusKey={draft?.nonce}
          />
        </div>
      </div>
    </section>
  );
};
