import React from 'react';
import { Plus, Archive, AlertTriangle, MessageSquare } from 'lucide-react';
import type { ChatSessionSummary } from './sessionTypes';

export interface SessionRailProps {
  sessions: ChatSessionSummary[];
  activeSessionId?: string;
  onSelectSession: (session: ChatSessionSummary) => void;
  onNewSession: () => void;
  onArchiveSession?: (sessionId: string) => void;
  isCreating?: boolean;
  collapsed?: boolean;
}

export const SessionRail: React.FC<SessionRailProps> = ({
  sessions,
  activeSessionId,
  onSelectSession,
  onNewSession,
  onArchiveSession,
  isCreating = false,
  collapsed = false,
}) => {
  const incidentSessions = sessions.filter((s) => s.kind === 'INCIDENT');
  const adhocSessions = sessions.filter(
    (s) => s.kind === 'ADHOC' && s.status !== 'ARCHIVED',
  );

  const unassignedCount = incidentSessions.filter(
    (s) => !s.has_operator_activity && s.status !== 'CLOSED',
  ).length;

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
      </div>

      <div className="assistant-rail-sections">
        <section className="assistant-rail-group" aria-labelledby="incident-group-heading">
          <div className="assistant-group-header">
            <h3 id="incident-group-heading" className="assistant-group-title">
              Đang xử lý
            </h3>
            {unassignedCount > 0 ? (
              <span className="assistant-unassigned-badge">
                Chưa tiếp nhận · {unassignedCount}
              </span>
            ) : null}
          </div>

          <ul className="assistant-session-list" role="list">
            {incidentSessions.length === 0 ? (
              <li className="assistant-empty-group-text">Không có sự cố nào đang mở</li>
            ) : (
              incidentSessions.map((s) => {
                const isActive = s.id === activeSessionId;
                return (
                  <li key={s.id} className="assistant-session-item">
                    <div
                      role="button"
                      tabIndex={0}
                      className={`assistant-session-card ${isActive ? 'active' : ''}`}
                      onClick={() => onSelectSession(s)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          onSelectSession(s);
                        }
                      }}
                      aria-current={isActive ? 'page' : undefined}
                    >
                      <div className="assistant-session-card-header">
                        <AlertTriangle size={14} className="incident-icon" />
                        <span className="assistant-session-title" title={s.title}>
                          {s.title}
                        </span>
                      </div>
                      <div className="assistant-session-meta">
                        <span className="assistant-scope-tag">
                          {s.scope.type === 'TARGET'
                            ? s.scope.target_id
                            : s.scope.type === 'LAB_SCENARIO'
                            ? s.scope.scenario_id
                            : 'Hệ thống'}
                        </span>
                        <time className="assistant-time-text">
                          {new Date(s.last_activity_at).toLocaleTimeString('vi-VN', {
                            hour: '2-digit',
                            minute: '2-digit',
                          })}
                        </time>
                      </div>
                    </div>
                  </li>
                );
              })
            )}
          </ul>
        </section>

        <section className="assistant-rail-group" aria-labelledby="adhoc-group-heading">
          <div className="assistant-group-header">
            <h3 id="adhoc-group-heading" className="assistant-group-title">
              Điều tra riêng
            </h3>
          </div>

          <ul className="assistant-session-list" role="list">
            {adhocSessions.length === 0 ? (
              <li className="assistant-empty-group-text">Chưa có phiên điều tra riêng</li>
            ) : (
              adhocSessions.map((s) => {
                const isActive = s.id === activeSessionId;
                return (
                  <li key={s.id} className="assistant-session-item">
                    <div
                      role="button"
                      tabIndex={0}
                      className={`assistant-session-card ${isActive ? 'active' : ''}`}
                      onClick={() => onSelectSession(s)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          onSelectSession(s);
                        }
                      }}
                      aria-current={isActive ? 'page' : undefined}
                    >
                      <div className="assistant-session-card-header">
                        <MessageSquare size={14} className="adhoc-icon" />
                        <span className="assistant-session-title" title={s.title}>
                          {s.title}
                        </span>
                        {onArchiveSession ? (
                          <button
                            type="button"
                            className="assistant-archive-btn"
                            title="Lưu trữ"
                            aria-label={`Lưu trữ phiên ${s.title}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              onArchiveSession(s.id);
                            }}
                          >
                            <Archive size={12} />
                          </button>
                        ) : null}
                      </div>
                      <div className="assistant-session-meta">
                        <span className="assistant-scope-tag">
                          {s.scope.type === 'TARGET'
                            ? s.scope.target_id
                            : s.scope.type === 'LAB_SCENARIO'
                            ? s.scope.scenario_id
                            : 'Hệ thống'}
                        </span>
                        <time className="assistant-time-text">
                          {new Date(s.last_activity_at).toLocaleTimeString('vi-VN', {
                            hour: '2-digit',
                            minute: '2-digit',
                          })}
                        </time>
                      </div>
                    </div>
                  </li>
                );
              })
            )}
          </ul>
        </section>
      </div>
    </nav>
  );
};
