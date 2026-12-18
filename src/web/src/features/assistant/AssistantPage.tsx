import type { SessionEventItem } from './sessionTypes';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { type InfiniteData, useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ArrowDown, Menu, RotateCw } from 'lucide-react';
import { AppLogo } from '../../components/AppLogo';
import { PageHeader } from '../../components/PageHeader';
import { fetchIncident, incidentKeys } from '../incidents/api';
import { AssistantTimeline } from './AssistantTimeline';
import { AgentActivity } from './AgentActivity';
import { ChatComposer } from './ChatComposer';
import { SessionRail } from './SessionRail';
import {
  activateSession,
  archiveSession,
  createSession,
  fetchSession,
  fetchSessionEvents,
  fetchSessions,
  SessionApiError,
  streamSession,
} from './sessionApi';
import { mergeSessionTimeline } from './mergeSessionTimeline';
import type {
  ActionTimelineItem,
  AssistantStreamEvent,
  TimelineItem,
} from './types';
import type { ChatSessionSummary, SessionListResponse, SessionScope } from './sessionTypes';
import { toolLabel } from './toolPresentation';
import { fetchChatModelOptions, updateSessionModel } from '../llm/api';
import { ModelPicker } from '../llm/ModelPicker';
import type { ChatModelOptions, LlmSelection } from '../llm/types';
import './assistant.css';

export const sessionKeys = {
  all: ['chat-sessions'] as const,
  list: (filters: Record<string, string>) => ['chat-sessions', 'list', filters] as const,
  detail: (id: string) => ['chat-sessions', 'detail', id] as const,
  events: (id: string) => ['chat-sessions', 'events', id] as const,
};

// Incident chats live in the incident workspace; this page lists free-form chats only.
const SESSION_FILTERS = { kind: 'ADHOC' };

// Distance from the bottom (px) within which new output keeps following the conversation.
const STICK_TO_BOTTOM_THRESHOLD = 120;

type SessionPages = InfiniteData<SessionListResponse, string | null>;

function renameInPages(pages: SessionPages | undefined, id: string, title: string): SessionPages | undefined {
  if (!pages) return pages;
  return {
    ...pages,
    pages: pages.pages.map((page) => ({
      ...page,
      items: page.items.map((s) => (s.id === id ? { ...s, title } : s)),
    })),
  };
}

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
  const { sessionId } = useParams<{ sessionId?: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [searchParams] = useSearchParams();
  const targetId = searchParams.get('target');
  const newScope: SessionScope = targetId ? { type: 'TARGET', target_id: targetId } : { type: 'SYSTEM' };

  const [isRailCollapsed, setIsRailCollapsed] = useState(false);
  const [input, setInput] = useState('');
  const [timeline, setTimeline] = useState<TimelineItem[]>([]);
  const [running, setRunning] = useState(false);
  const [activityPhase, setActivityPhase] = useState('Đang phân tích yêu cầu');
  const [error, setError] = useState<string | null>(null);
  const [busyError, setBusyError] = useState<{ activeRunId?: string } | null>(null);
  const [isCreatingSession, setIsCreatingSession] = useState(false);
  const [showJumpToLatest, setShowJumpToLatest] = useState(false);
  const [draftSelection, setDraftSelection] = useState<LlmSelection | null>(null);
  const [pendingModelSessionId, setPendingModelSessionId] = useState<string | null>(null);
  const controllerRef = useRef<AbortController | null>(null);
  const orderRef = useRef(0);
  const streamedEventsRef = useRef<AssistantStreamEvent[]>([]);
  const persistedEventsRef = useRef<SessionEventItem[]>([]);
  const scrollerRef = useRef<HTMLElement | null>(null);
  // Captures the operator's intent at scroll time: reading older output pauses auto-follow.
  const stickToBottomRef = useRef(true);

  const {
    data: sessionPages,
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
  } = useInfiniteQuery({
    queryKey: sessionKeys.list(SESSION_FILTERS),
    queryFn: ({ pageParam }) => fetchSessions({ ...SESSION_FILTERS, ...(pageParam ? { cursor: pageParam } : {}) }),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? null,
    refetchInterval: 5_000,
  });
  const sessions: ChatSessionSummary[] = sessionPages?.pages.flatMap((page) => page.items) ?? [];

  const { data: activeSessionData } = useQuery({
    queryKey: sessionKeys.detail(sessionId!),
    queryFn: () => fetchSession(sessionId!),
    enabled: Boolean(sessionId),
    refetchInterval: 3_000,
  });
  const activeSession = activeSessionData ?? sessions.find((s) => s.id === sessionId);
  // Incident conversations live in the incident workspace next to the RCA graph.
  const incidentId = activeSession?.kind === 'INCIDENT' ? activeSession.incident_id : null;
  const { data: linkedIncident } = useQuery({
    queryKey: incidentKeys.detail(incidentId!),
    queryFn: () => fetchIncident(incidentId!),
    enabled: Boolean(incidentId),
  });
  const workspaceAlertId = linkedIncident?.alerts[0]?.id;
  const modelOptionsQuery = useQuery({
    queryKey: ['llm', 'chat-options'],
    queryFn: fetchChatModelOptions,
    staleTime: 30_000,
  });
  const modelOptions = modelOptionsQuery.data ?? { items: [], assistant_default: null } satisfies ChatModelOptions;

  const { data: serverEvents } = useQuery({
    queryKey: sessionKeys.events(sessionId!),
    queryFn: () => fetchSessionEvents(sessionId!),
    enabled: Boolean(sessionId),
    refetchInterval: 3_000,
  });

  useEffect(() => {
    streamedEventsRef.current = [];
    persistedEventsRef.current = [];
    setTimeline([]);
    orderRef.current = 0;
    setBusyError(null);
    setError(null);
  }, [sessionId]);

  useEffect(() => {
    if (!serverEvents) return;
    persistedEventsRef.current = serverEvents;
    setTimeline((items) => mergeSessionTimeline(items, serverEvents, streamedEventsRef.current));
    orderRef.current = Math.max(orderRef.current, ...serverEvents.map((event) => event.sequence + 1));
  }, [serverEvents, sessionId]);

  const scrollToLatest = useCallback(() => {
    const el = scrollerRef.current;
    if (el) el.scrollTop = el.scrollHeight;
    stickToBottomRef.current = true;
    setShowJumpToLatest(false);
  }, []);

  const handleChatScroll = () => {
    const el = scrollerRef.current;
    if (!el) return;
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    const atBottom = distance <= STICK_TO_BOTTOM_THRESHOLD;
    stickToBottomRef.current = atBottom;
    setShowJumpToLatest(!atBottom);
  };

  // Opening a session starts at its latest message.
  useEffect(() => {
    setPendingModelSessionId(null);
    stickToBottomRef.current = true;
    setShowJumpToLatest(false);
  }, [sessionId]);

  const handleModelChange = async (selection: LlmSelection | null) => {
    if (!sessionId || !activeSession) {
      setDraftSelection(selection);
      return;
    }
    const targetId = sessionId;
    setPendingModelSessionId(targetId);
    setError(null);
    try {
      const updated = await updateSessionModel(targetId, selection, activeSession.llm_selection_revision ?? 0);
      queryClient.setQueryData(sessionKeys.detail(targetId), (old: any) =>
        old ? { ...old, llm_selection: updated.llm_selection, llm_selection_revision: updated.llm_selection_revision } : old,
      );
    } catch (changeError) {
      setError(changeError instanceof Error ? changeError.message : 'Không thể đổi model cho cuộc chat này.');
      queryClient.invalidateQueries({ queryKey: sessionKeys.detail(targetId) });
    } finally {
      setPendingModelSessionId((current) => current === targetId ? null : current);
    }
  };

  // Follow streamed output only while the operator is at the bottom.
  useEffect(() => {
    const el = scrollerRef.current;
    if (el && stickToBottomRef.current) el.scrollTop = el.scrollHeight;
  }, [timeline, running, activityPhase]);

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

  const handleNewSession = async () => {
    try {
      setIsCreatingSession(true);
      const newSession = await createSession(newScope, draftSelection);
      queryClient.invalidateQueries({ queryKey: sessionKeys.all });
      navigate(`/assistant/${newSession.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể tạo phiên mới');
    } finally {
      setIsCreatingSession(false);
    }
  };

  const handleArchiveSession = async (sId: string) => {
    try {
      await archiveSession(sId);
      queryClient.invalidateQueries({ queryKey: sessionKeys.all });
      if (sessionId === sId) {
        navigate('/assistant');
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể lưu trữ phiên');
    }
  };

  const handleActivateSession = async () => {
    if (!activeSession) return;
    try {
      await activateSession(activeSession.id);
      queryClient.invalidateQueries({ queryKey: sessionKeys.all });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể kích hoạt lại phiên');
    }
  };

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
      event.type === 'error' ||
      event.type === 'run_started' ||
      event.type === 'run_completed'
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
    if (!message || running || activeSession?.status === 'CLOSED') return;

    let targetSessionId = sessionId;
    if (!targetSessionId) {
      try {
        const newSession = await createSession(newScope, draftSelection);
        targetSessionId = newSession.id;
        queryClient.invalidateQueries({ queryKey: sessionKeys.all });
        navigate(`/assistant/${newSession.id}`, { replace: true });
      } catch (createErr) {
        setError(createErr instanceof Error ? createErr.message : 'Không thể khởi tạo phiên làm việc.');
        return;
      }
    }

    // Sending is an explicit request to follow the new turn.
    stickToBottomRef.current = true;
    setShowJumpToLatest(false);
    append({
      kind: 'user',
      sequence: nextSequence(),
      content: message,
      actor: { source: 'WEB', actor_id: 'web-operator' },
    });
    setInput('');
    setError(null);
    setBusyError(null);
    setRunning(true);
    setActivityPhase('Đang phân tích yêu cầu');

    const controller = new AbortController();
    controllerRef.current = controller;

    try {
      await streamSession(
        targetSessionId,
        message,
        {
          onEvent: (event) => {
            applyEvent(event);
            if (event.type === 'session_updated') {
              const nextTitle = typeof event.payload.title === 'string' ? event.payload.title : undefined;
              if (nextTitle && targetSessionId) {
                queryClient.setQueryData(sessionKeys.detail(targetSessionId), (old: any) =>
                  old ? { ...old, title: nextTitle } : old,
                );
                queryClient.setQueryData<SessionPages>(sessionKeys.list(SESSION_FILTERS), (old) =>
                  renameInPages(old, targetSessionId!, nextTitle),
                );
              }
            }
          },
          onError: (streamError) => setError(streamError.message),
        },
        controller.signal,
      );
      queryClient.invalidateQueries({ queryKey: sessionKeys.detail(targetSessionId) });
      queryClient.invalidateQueries({ queryKey: sessionKeys.list(SESSION_FILTERS) });
      queryClient.invalidateQueries({ queryKey: sessionKeys.events(targetSessionId) });
    } catch (streamError) {
      if (!controller.signal.aborted) {
        const isBusy =
          (streamError instanceof SessionApiError ||
            (streamError as any)?.name === 'SessionApiError' ||
            (streamError as any)?.code === 'SESSION_BUSY') &&
          (streamError as any)?.code === 'SESSION_BUSY';
        if (isBusy) {
          setBusyError({ activeRunId: (streamError as any)?.active_run_id });
        } else {
          const messageText =
            streamError instanceof Error ? streamError.message : 'Không thể kết nối tới dịch vụ phân tích.';
          setError(messageText);
          append({ kind: 'error', sequence: nextSequence(), content: messageText });
        }
      }
    } finally {
      if (controllerRef.current === controller) controllerRef.current = null;
      setRunning(false);
    }
  };

  if (workspaceAlertId) return <Navigate to={`/alerts/${workspaceAlertId}`} replace />;

  const title = activeSession?.title || 'Phân tích vận hành';
  const scopeTarget = activeSession?.scope.type === 'TARGET' ? activeSession.scope.target_id : sessionId ? null : targetId;

  return (
    <div className="investigation-page assistant-workspace">
      <nav className="investigation-breadcrumb" aria-label="Đường dẫn">
        <Link to="/assistant">Trợ lý AI</Link>
        {sessionId ? (
          <>
            <span aria-hidden="true">/</span>
            <span>{title}</span>
          </>
        ) : null}
      </nav>

      <PageHeader
        title={title}
        description={scopeTarget ? <>Phạm vi mục tiêu <b className="mono">{scopeTarget}</b></> : undefined}
      />

      <div className="assistant-shell">
        <SessionRail
          sessions={sessions}
          activeSessionId={sessionId}
          onSelectSession={(s) => navigate(`/assistant/${s.id}`)}
          onNewSession={handleNewSession}
          onArchiveSession={handleArchiveSession}
          isCreating={isCreatingSession}
          collapsed={isRailCollapsed}
          hasMore={Boolean(hasNextPage)}
          isLoadingMore={isFetchingNextPage}
          onLoadMore={() => void fetchNextPage()}
        />

        <div className="assistant-page">
          <button
            type="button"
            className="assistant-rail-toggle"
            aria-expanded={!isRailCollapsed}
            aria-label="Danh sách phiên làm việc"
            onClick={() => setIsRailCollapsed((prev) => !prev)}
          >
            <Menu size={14} style={{ marginRight: 6 }} />
            {isRailCollapsed ? 'Hiện danh sách phiên' : 'Ẩn danh sách phiên'}
          </button>

          {activeSession?.status === 'ARCHIVED' && (
            <div className="assistant-banner-archived" role="status">
              <span>Phiên này đã được lưu trữ do không hoạt động.</span>
              <button
                type="button"
                className="assistant-banner-action-btn"
                onClick={handleActivateSession}
              >
                Tiếp tục cuộc hội thoại
              </button>
            </div>
          )}

          {activeSession?.status === 'CLOSED' && (
            <div className="assistant-banner-closed" role="status">
              <span>Phiên sự cố này đã kết thúc và được lưu trữ phục vụ đối soát.</span>
            </div>
          )}

          {busyError && (
            <div className="assistant-banner-busy" role="alert">
              <span>
                Phiên làm việc đang bận xử lý yêu cầu khác (Run ID: {busyError.activeRunId || 'đang chạy'}). Vui lòng chờ...
              </span>
            </div>
          )}

          <div className="assistant-chat-region">
            <main className="assistant-chat-scroll" ref={scrollerRef} onScroll={handleChatScroll}>
              {timeline.length === 0 ? (
                <section className="assistant-empty-state" aria-label="Bắt đầu phiên điều tra">
                  <AppLogo className="assistant-empty-logo" size={52} />
                  <h2>Bắt đầu một phiên điều tra.</h2>
                  <div className="assistant-suggestions">
                    {SUGGESTIONS.map((suggestion) => (
                      <button
                        type="button"
                        key={suggestion}
                        onClick={() => setInput(suggestion)}
                      >
                        {suggestion}
                        <RotateCw size={13} />
                      </button>
                    ))}
                  </div>
                </section>
              ) : (
                <div className="assistant-conversation">
                  <AssistantTimeline items={timeline} onActionUpdated={handleActionUpdated} running={running} />
                  {running ? <AgentActivity phase={activityPhase} /> : null}
                </div>
              )}
            </main>
            {showJumpToLatest ? (
              <button type="button" className="assistant-jump-latest" onClick={scrollToLatest}>
                <ArrowDown size={13} />
                <span>Về tin mới nhất</span>
              </button>
            ) : null}
          </div>

          {error ? (
            <div className="assistant-error-banner" role="alert">
              {error}
            </div>
          ) : null}

          <ChatComposer
            value={input}
            disabled={activeSession?.status === 'CLOSED'}
            running={running}
            onChange={setInput}
            onSubmit={() => void send()}
            onCancel={() => controllerRef.current?.abort()}
            modelSelector={(
              <ModelPicker
                value={sessionId ? activeSession?.llm_selection ?? null : draftSelection}
                options={modelOptions}
                disabled={running || activeSession?.status === 'CLOSED' || modelOptionsQuery.isLoading || Boolean(modelOptionsQuery.error)}
                pending={pendingModelSessionId === sessionId}
                error={modelOptionsQuery.error ? 'error' : null}
                onRetry={() => void modelOptionsQuery.refetch()}
                onChange={(selection) => void handleModelChange(selection)}
              />
            )}
          />
        </div>
      </div>
    </div>
  );
};
