import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Archive,
  ChevronDown,
  ChevronRight,
  Loader2,
  MessageSquare,
  Plus,
  Search,
  X,
} from 'lucide-react';
import type { ChatSessionSummary } from './sessionTypes';

export interface SessionRailProps {
  sessions: ChatSessionSummary[];
  activeSessionId?: string;
  onSelectSession: (session: ChatSessionSummary) => void;
  onNewSession: () => void;
  onArchiveSession?: (sessionId: string) => void;
  isCreating?: boolean;
  collapsed?: boolean;
  hasMore?: boolean;
  isLoadingMore?: boolean;
  onLoadMore?: () => void;
  /** Injectable clock so recency grouping is deterministic in tests. */
  now?: Date;
}

// Long lists stay scannable: each group previews a few rows and expands on demand.
const PREVIEW_LIMIT = 8;
const DAY_MS = 86_400_000;

type RecencyBucket = 'Hôm nay' | 'Hôm qua' | '7 ngày qua' | 'Cũ hơn';
const BUCKET_ORDER: RecencyBucket[] = ['Hôm nay', 'Hôm qua', '7 ngày qua', 'Cũ hơn'];

function startOfDay(date: Date): number {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
}

function recencyBucket(iso: string, now: Date): RecencyBucket {
  const dayDiff = Math.round((startOfDay(now) - startOfDay(new Date(iso))) / DAY_MS);
  if (dayDiff <= 0) return 'Hôm nay';
  if (dayDiff === 1) return 'Hôm qua';
  if (dayDiff < 7) return '7 ngày qua';
  return 'Cũ hơn';
}

function activityLabel(iso: string, now: Date): string {
  const date = new Date(iso);
  if (startOfDay(date) === startOfDay(now)) {
    return date.toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' });
  }
  // Built by hand: ICU data differs between Node and browsers (01-08 vs 01/08).
  const pad = (value: number) => String(value).padStart(2, '0');
  return `${pad(date.getDate())}/${pad(date.getMonth() + 1)}`;
}

function scopeLabel(session: ChatSessionSummary): string {
  if (session.scope.type === 'TARGET') return session.scope.target_id;
  if (session.scope.type === 'LAB_SCENARIO') return session.scope.scenario_id;
  return 'Hệ thống';
}

function byRecentActivity(a: ChatSessionSummary, b: ChatSessionSummary): number {
  return new Date(b.last_activity_at).getTime() - new Date(a.last_activity_at).getTime();
}

function previewSessions(
  sessions: ChatSessionSummary[],
  expanded: boolean,
  activeSessionId: string | undefined,
): ChatSessionSummary[] {
  if (expanded || sessions.length <= PREVIEW_LIMIT) return sessions;
  // Never hide the session the operator is looking at.
  return sessions.filter((s, index) => index < PREVIEW_LIMIT || s.id === activeSessionId);
}

interface SessionRowProps {
  session: ChatSessionSummary;
  active: boolean;
  now: Date;
  onSelect: (session: ChatSessionSummary) => void;
  onArchive?: (sessionId: string) => void;
}

const SessionRow: React.FC<SessionRowProps> = ({ session, active, now, onSelect, onArchive }) => {
  return (
    <li className="assistant-session-item">
      <div
        role="button"
        tabIndex={0}
        className={`assistant-session-card ${active ? 'active' : ''}`}
        onClick={() => onSelect(session)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            onSelect(session);
          }
        }}
        aria-current={active ? 'page' : undefined}
      >
        <div className="assistant-session-card-header">
          <MessageSquare size={14} className="adhoc-icon" />
          <span className="assistant-session-title" title={session.title}>
            {session.title}
          </span>
          {onArchive ? (
            <button
              type="button"
              className="assistant-archive-btn"
              title="Lưu trữ"
              aria-label={`Lưu trữ phiên ${session.title}`}
              onClick={(e) => {
                e.stopPropagation();
                onArchive(session.id);
              }}
            >
              <Archive size={12} />
            </button>
          ) : null}
        </div>
        <div className="assistant-session-meta">
          <span className="assistant-scope-tag">{scopeLabel(session)}</span>
          <time className="assistant-time-text" dateTime={session.last_activity_at}>
            {activityLabel(session.last_activity_at, now)}
          </time>
        </div>
      </div>
    </li>
  );
};

interface ExpandToggleProps {
  hidden: number;
  expanded: boolean;
  onToggle: () => void;
}

const ExpandToggle: React.FC<ExpandToggleProps> = ({ hidden, expanded, onToggle }) =>
  hidden > 0 || expanded ? (
    <button type="button" className="assistant-rail-more" onClick={onToggle}>
      {expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
      <span>{expanded ? 'Thu gọn' : `Xem thêm ${hidden} phiên`}</span>
    </button>
  ) : null;

export const SessionRail: React.FC<SessionRailProps> = ({
  sessions,
  activeSessionId,
  onSelectSession,
  onNewSession,
  onArchiveSession,
  isCreating = false,
  collapsed = false,
  hasMore = false,
  isLoadingMore = false,
  onLoadMore,
  now: nowProp,
}) => {
  const [query, setQuery] = useState('');
  const [expandedAdhoc, setExpandedAdhoc] = useState(false);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const now = nowProp ?? new Date();

  const folded = query.trim().toLocaleLowerCase('vi');
  const searching = folded.length > 0;

  // Incident conversations belong to the incident workspace; this rail lists free-form chats only.
  const adhocSessions = useMemo(() => {
    const matches = (s: ChatSessionSummary) =>
      !folded ||
      s.title.toLocaleLowerCase('vi').includes(folded) ||
      scopeLabel(s).toLocaleLowerCase('vi').includes(folded);
    return sessions
      .filter((s) => s.kind === 'ADHOC' && s.status !== 'ARCHIVED' && matches(s))
      .sort(byRecentActivity);
  }, [sessions, folded]);

  const shownAdhoc = previewSessions(adhocSessions, expandedAdhoc || searching, activeSessionId);

  const adhocBuckets = BUCKET_ORDER.map((bucket) => ({
    bucket,
    items: shownAdhoc.filter((s) => recencyBucket(s.last_activity_at, now) === bucket),
  })).filter((group) => group.items.length > 0);

  // Bring the selected session into view when it changes (e.g. deep link from Lab).
  useEffect(() => {
    const activeRow = scrollRef.current?.querySelector<HTMLElement>('[aria-current="page"]');
    activeRow?.scrollIntoView?.({ block: 'nearest' });
  }, [activeSessionId]);

  const row = (s: ChatSessionSummary) => (
    <SessionRow
      key={s.id}
      session={s}
      active={s.id === activeSessionId}
      now={now}
      onSelect={onSelectSession}
      onArchive={onArchiveSession}
    />
  );

  return (
    <nav
      className={`assistant-session-rail ${collapsed ? 'collapsed' : ''}`}
      aria-label="Danh sách phiên làm việc"
    >
      <div className="assistant-rail-header">
        <button
          type="button"
          className="assistant-new-session-btn"
          onClick={onNewSession}
          disabled={isCreating}
        >
          <Plus size={16} />
          <span>Cuộc hội thoại mới</span>
        </button>
        <label className="assistant-rail-search">
          <Search size={13} aria-hidden="true" />
          <input
            type="search"
            aria-label="Tìm phiên"
            placeholder="Tìm theo tên hoặc đối tượng…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          {query ? (
            <button type="button" aria-label="Xóa tìm kiếm" onClick={() => setQuery('')}>
              <X size={12} />
            </button>
          ) : null}
        </label>
      </div>

      <div className="assistant-rail-scroll" ref={scrollRef}>
        <section className="assistant-rail-group" aria-labelledby="adhoc-group-heading">
          <div className="assistant-group-header">
            <h3 id="adhoc-group-heading" className="assistant-group-title">
              Cuộc hội thoại
            </h3>
            {adhocSessions.length > 0 ? (
              <span className="assistant-group-count">{adhocSessions.length}</span>
            ) : null}
          </div>
          {adhocBuckets.length === 0 ? (
            <ul className="assistant-session-list" role="list">
              <li className="assistant-empty-group-text">
                {searching ? 'Không có phiên phù hợp' : 'Chưa có cuộc hội thoại nào'}
              </li>
            </ul>
          ) : (
            adhocBuckets.map(({ bucket, items }) => (
              <div key={bucket} className="assistant-rail-bucket">
                <h4 className="assistant-bucket-title">{bucket}</h4>
                <ul className="assistant-session-list" role="list">
                  {items.map(row)}
                </ul>
              </div>
            ))
          )}
          {!searching ? (
            <ExpandToggle
              hidden={adhocSessions.length - shownAdhoc.length}
              expanded={expandedAdhoc}
              onToggle={() => setExpandedAdhoc((v) => !v)}
            />
          ) : null}
        </section>

        {hasMore && onLoadMore ? (
          <button
            type="button"
            className="assistant-rail-load-more"
            onClick={onLoadMore}
            disabled={isLoadingMore}
          >
            {isLoadingMore ? <Loader2 size={13} className="is-spinning" /> : null}
            <span>{isLoadingMore ? 'Đang tải…' : 'Tải thêm phiên cũ hơn'}</span>
          </button>
        ) : null}
      </div>
    </nav>
  );
};
