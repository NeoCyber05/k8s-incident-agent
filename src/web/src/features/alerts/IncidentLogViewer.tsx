import React, { useMemo, useState } from 'react';
import { Search, ScrollText } from 'lucide-react';
import { Evidence, LogEntry } from '../../api/types';

interface IncidentLogViewerProps {
  evidences?: Evidence[];
}

interface IncidentLogEntry extends LogEntry {
  evidenceId: string;
  rowId: string;
}

const formatTimestamp = (value?: string | null) => {
  if (!value) return 'Unknown time';
  const timestamp = new Date(value);
  return Number.isNaN(timestamp.getTime()) ? value : timestamp.toLocaleString();
};

export const IncidentLogViewer: React.FC<IncidentLogViewerProps> = ({ evidences = [] }) => {
  const [query, setQuery] = useState('');
  const [severity, setSeverity] = useState('ALL');
  const [selectedLogId, setSelectedLogId] = useState<string | null>(null);
  const logEvidences = useMemo(
    () => evidences.filter((evidence) => evidence.type.toUpperCase() === 'LOG'),
    [evidences]
  );
  const logs = useMemo<IncidentLogEntry[]>(
    () => logEvidences.flatMap((evidence) =>
      (evidence.parsed || []).map((entry, index) => ({
        ...entry,
        evidenceId: evidence.id,
        rowId: `${evidence.id}-${index}`,
      }))
    ),
    [logEvidences]
  );
  const selectedLog = logs.find((log) => log.rowId === selectedLogId);
  const rawSnapshots = logEvidences.filter(
    (evidence) => (!evidence.parsed || evidence.parsed.length === 0) && evidence.redacted_excerpt
  );
  const evidenceProfiles = Array.from(new Set(logEvidences
    .map((evidence) => evidence.parameters?.profile_log_type)
    .filter((value): value is string => typeof value === 'string')));
  const evidenceRange = logEvidences[0]?.time_range;
  const severities = useMemo(
    () => Array.from(new Set(logs.map((log) => (log.severity || 'INFO').toUpperCase()))).sort(),
    [logs]
  );
  const filteredLogs = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return logs.filter((log) => {
      const matchesSeverity = severity === 'ALL' || (log.severity || 'INFO').toUpperCase() === severity;
      const searchable = [log.message, log.service, log.event_type, log.environment]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
      return matchesSeverity && (!needle || searchable.includes(needle));
    });
  }, [logs, query, severity]);

  return (
    <section className="incident-logs" aria-labelledby="incident-logs-title">
      <header className="incident-logs-header">
        <div className="incident-logs-title">
          <ScrollText size={16} />
          <div>
            <h4 id="incident-logs-title">Incident logs</h4>
            <p>Snapshot used by this RCA run</p>
          </div>
        </div>
        <span className="badge badge-square" data-tone="info">
          {filteredLogs.length === logs.length ? logs.length : `${filteredLogs.length}/${logs.length}`} entries
        </span>
      </header>

      {logEvidences.length > 0 && (
        <div className="incident-log-context" aria-label="Log evidence context">
          <span><b>Queries</b> {logEvidences.map((evidence) => evidence.query_template_id).join(', ')}</span>
          {evidenceProfiles.map((profile) => <span className="mono" key={profile}>{profile}</span>)}
          {typeof evidenceRange?.start === 'string' && typeof evidenceRange?.end === 'string' && (
            <span><b>Window</b> {formatTimestamp(evidenceRange.start)} — {formatTimestamp(evidenceRange.end)}</span>
          )}
        </div>
      )}

      {logs.length > 0 ? (
        <>
          <div className="incident-log-toolbar">
            <label className="incident-log-search">
              <Search size={13} />
              <input
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                aria-label="Search incident logs"
                placeholder="Search message, service or event"
              />
            </label>
            <select
              className="incident-log-severity-filter"
              value={severity}
              onChange={(event) => setSeverity(event.target.value)}
              aria-label="Filter log severity"
            >
              <option value="ALL">All severities</option>
              {severities.map((item) => <option value={item} key={item}>{item}</option>)}
            </select>
          </div>

          <div className="incident-log-table-wrap">
            <table className="incident-log-table">
              <thead>
                <tr>
                  <th>Time</th>
                  <th>Severity</th>
                  <th>Service</th>
                  <th>Event</th>
                  <th>Message</th>
                </tr>
              </thead>
              <tbody>
                {filteredLogs.map((log) => (
                  <tr key={log.rowId} data-selected={selectedLogId === log.rowId || undefined}>
                    <td className="mono">{formatTimestamp(log.timestamp)}</td>
                    <td>
                      <span className="log-severity" data-severity={(log.severity || 'INFO').toLowerCase()}>
                        {log.severity || 'INFO'}
                      </span>
                    </td>
                    <td className="mono">{log.service || 'unknown-service'}</td>
                    <td className="mono">{log.event_type || 'unknown'}</td>
                    <td>
                      <button
                        type="button"
                        className="incident-log-message"
                        aria-label={`View log details: ${log.message || 'Empty log message'}`}
                        aria-pressed={selectedLogId === log.rowId}
                        onClick={() => setSelectedLogId(
                          selectedLogId === log.rowId ? null : log.rowId
                        )}
                      >
                        {log.message || 'Empty log message'}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {filteredLogs.length === 0 && (
              <div className="incident-logs-empty">No logs match the current filters.</div>
            )}
          </div>

          {selectedLog && (
            <aside className="incident-log-detail" aria-labelledby="log-detail-title">
              <div className="incident-log-detail-header">
                <h5 id="log-detail-title">Log details</h5>
                <span className="mono">{selectedLog.evidenceId}</span>
              </div>
              <dl className="incident-log-fields">
                <div><dt>Environment</dt><dd>{selectedLog.environment || 'unknown'}</dd></div>
                <div><dt>Timestamp</dt><dd>{formatTimestamp(selectedLog.timestamp)}</dd></div>
                <div><dt>Attributes</dt><dd><pre>{JSON.stringify(selectedLog.attributes || {}, null, 2)}</pre></dd></div>
              </dl>
            </aside>
          )}
        </>
      ) : rawSnapshots.length > 0 ? (
        <div className="incident-log-raw-list">
          {rawSnapshots.map((evidence) => (
            <article className="incident-log-raw" key={evidence.id}>
              <div className="incident-log-raw-header">
                <span>Raw redacted snapshot</span>
                <span className="mono">{evidence.query_template_id}</span>
              </div>
              <pre>{evidence.redacted_excerpt}</pre>
            </article>
          ))}
        </div>
      ) : <div className="incident-logs-empty">No log evidence was captured for this RCA run.</div>}
    </section>
  );
};
