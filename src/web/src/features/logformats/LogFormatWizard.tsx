import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import {
  SEMANTIC_FIELDS,
  SNIPPET_TARGETS,
  createLogFormat,
  detectFormat,
  fetchLlmTarget,
  fetchLogFormat,
  fetchSnippets,
  inferWithLlm,
  listServices,
  previewFormat,
  updateLogFormat,
  type DetectCandidate,
  type DetectResponse,
  type LogFormat,
  type Multiline,
  type ParserKind,
  type ProfileDraft,
  type SavePayload,
  type SemanticField,
  type SnippetTarget,
  type SourceInfo,
} from './api';
import '../integrations/integrations.css';
import './logformats.css';

const STEPS = ['Dán log mẫu', 'Parse & xem trước', 'Map trường', 'Lưu & kết nối'] as const;
const PARSERS: ParserKind[] = ['json', 'logfmt', 'regexp', 'pattern', 'raw'];
const SEMANTIC_LABELS: Record<SemanticField, string> = {
  timestamp: 'Thời gian',
  severity: 'Mức độ',
  message: 'Nội dung',
  event_type: 'Loại sự kiện',
};
const SNIPPET_LABELS: Record<SnippetTarget, string> = {
  alloy: 'Grafana Alloy',
  otel_collector: 'OTel Collector',
  fluent_bit: 'Fluent Bit',
  curl: 'curl (Loki push)',
};
const PREVIEW_LOG_TYPE = 'preview_draft';

export type WizardMode = 'new' | 'edit' | 'clone';

function draftFromCandidate(candidate: DetectCandidate, logType: string, multiline: Multiline | null): ProfileDraft {
  return {
    log_type: logType,
    parser: candidate.parser,
    parser_expression: candidate.parser_expression,
    field_mapping: { ...candidate.field_mapping },
    severity_mapping: { ...candidate.severity_mapping },
    multiline,
  };
}

function draftFromExisting(existing: LogFormat, mode: WizardMode): ProfileDraft {
  return {
    log_type: mode === 'edit' ? existing.log_type : `${existing.log_type}_custom`,
    parser: existing.parser,
    parser_expression: existing.parser_expression,
    field_mapping: { ...existing.field_mapping },
    severity_mapping: { ...existing.severity_mapping },
    multiline: existing.multiline,
  };
}

function useDebounced<T>(value: T, delay: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

function severityText(mapping: Record<string, string>): string {
  return Object.entries(mapping).map(([source, level]) => `${source}=${level}`).join('\n');
}

function parseSeverityText(text: string): Record<string, string> {
  const mapping: Record<string, string> = {};
  for (const line of text.split('\n')) {
    const separator = line.indexOf('=');
    if (separator > 0) mapping[line.slice(0, separator).trim()] = line.slice(separator + 1).trim().toUpperCase();
  }
  return mapping;
}

export function LogFormatWizardPage() {
  const { logType } = useParams();
  const [searchParams] = useSearchParams();
  const sourceType = logType ?? searchParams.get('from') ?? undefined;
  const mode: WizardMode = logType ? 'edit' : sourceType ? 'clone' : 'new';
  const existing = useQuery({
    queryKey: ['log-format', sourceType],
    queryFn: () => fetchLogFormat(sourceType!),
    enabled: Boolean(sourceType),
  });
  if (sourceType && existing.isLoading) return <StatePanel state="loading" title="Đang tải profile…" />;
  if (sourceType && existing.isError) {
    return <StatePanel state="error" title="Không tải được profile" description={(existing.error as Error).message} />;
  }
  return <LogFormatWizard mode={mode} existing={existing.data} />;
}

export function LogFormatWizard({ mode, existing }: { mode: WizardMode; existing?: LogFormat }) {
  const queryClient = useQueryClient();
  const [step, setStep] = useState(0);
  const [sampleText, setSampleText] = useState((existing?.sample_records ?? []).join('\n'));
  const [detection, setDetection] = useState<DetectResponse | null>(null);
  const [draft, setDraft] = useState<ProfileDraft | null>(existing ? draftFromExisting(existing, mode) : null);
  const [services, setServices] = useState<string[]>(mode === 'edit' && existing ? existing.services : []);
  const [source, setSource] = useState<SourceInfo>({
    detector_id: existing?.source.detector_id ?? 'manual',
    llm_assisted: Boolean(existing?.source.llm_assisted),
  });
  const [severityDraft, setSeverityDraft] = useState(severityText(draft?.severity_mapping ?? {}));
  const [llmConsent, setLlmConsent] = useState(false);
  const [saved, setSaved] = useState<LogFormat | null>(null);
  const records = detection?.records ?? [];

  const detectMutation = useMutation({
    mutationFn: () => detectFormat(sampleText),
    onSuccess: (result) => {
      setDetection(result);
      if (!draft) {
        const best = result.candidates[0];
        const next = draftFromCandidate(best, '', result.multiline);
        setDraft(next);
        setSeverityDraft(severityText(next.severity_mapping));
        setSource({ detector_id: best.detector_id, llm_assisted: false });
      }
      setStep(1);
    },
  });

  const debouncedDraft = useDebounced(draft, 400);
  const preview = useQuery({
    queryKey: ['log-format-preview', debouncedDraft, records],
    queryFn: () => previewFormat({ ...debouncedDraft!, log_type: debouncedDraft!.log_type || PREVIEW_LOG_TYPE }, records),
    enabled: step >= 1 && Boolean(debouncedDraft) && records.length > 0,
    retry: false,
  });

  const llmTarget = useQuery({
    queryKey: ['log-format-llm-target'],
    queryFn: fetchLlmTarget,
    enabled: step === 1 && Boolean(detection?.suggest_llm),
  });
  const inferMutation = useMutation({
    mutationFn: () => inferWithLlm(records),
    onSuccess: (candidate) => {
      setDetection((current) => (current ? { ...current, candidates: [candidate, ...current.candidates] } : current));
      setDraft((current) => draftFromCandidate(candidate, current?.log_type ?? '', detection?.multiline ?? null));
      setSource({ detector_id: 'llm', llm_assisted: true });
    },
  });

  const knownServices = useQuery({ queryKey: ['log-format-services'], queryFn: listServices, enabled: step === 3 });
  const saveMutation = useMutation({
    mutationFn: () => {
      const payload: SavePayload = { draft: draft!, services, sample_records: records, source };
      return mode === 'edit' && existing
        ? updateLogFormat(existing.log_type, payload, existing.revision ?? 1)
        : createLogFormat(payload);
    },
    onSuccess: (result) => {
      setSaved(result);
      void queryClient.invalidateQueries({ queryKey: ['log-formats'] });
    },
  });

  const fieldOptions = useMemo(() => {
    const names = new Set<string>();
    for (const row of preview.data?.rows ?? []) Object.keys(row.fields).forEach((name) => names.add(name));
    Object.values(draft?.field_mapping ?? {}).forEach((name) => name && names.add(name));
    return [...names].sort();
  }, [preview.data, draft]);

  const update = (patch: Partial<ProfileDraft>) => setDraft((current) => (current ? { ...current, ...patch } : current));
  const chooseCandidate = (candidate: DetectCandidate) => {
    const next = draftFromCandidate(candidate, draft?.log_type ?? '', detection?.multiline ?? null);
    setDraft(next);
    setSeverityDraft(severityText(next.severity_mapping));
    setSource({ detector_id: candidate.detector_id, llm_assisted: candidate.detector_id === 'llm' });
  };

  const title = mode === 'edit' ? `Sửa định dạng ${existing?.log_type}` : 'Thêm định dạng log';
  return (
    <div className="logformat-page">
      <PageHeader
        eyebrow={<Link to="/settings/log-formats">Định dạng log</Link>}
        title={title}
        description="Dán log mẫu, hệ thống tự nhận dạng và sinh parser. Không cần viết YAML."
      />
      <ol className="logformat-steps" aria-label="Các bước">
        {STEPS.map((label, index) => (
          <li key={label} aria-current={index === step ? 'step' : undefined} className={index <= step ? 'is-reached' : ''}>
            {label}
          </li>
        ))}
      </ol>

      {step === 0 ? (
        <section className="logformat-panel">
          <label htmlFor="logformat-sample">Log mẫu (tối đa 64 KB, khoảng 50 bản ghi)</label>
          <textarea
            id="logformat-sample"
            rows={14}
            spellCheck={false}
            value={sampleText}
            onChange={(event) => setSampleText(event.target.value)}
          />
          <div className="logformat-actions">
            <input
              type="file"
              accept=".log,.txt,.json"
              aria-label="Tải file log"
              onChange={async (event) => {
                const file = event.target.files?.[0];
                if (file) setSampleText(await file.text());
              }}
            />
            <button type="button" onClick={() => detectMutation.mutate()} disabled={!sampleText.trim() || detectMutation.isPending}>
              Phân tích
            </button>
          </div>
          {detectMutation.isError ? <p role="alert">{(detectMutation.error as Error).message}</p> : null}
        </section>
      ) : null}

      {step === 1 && draft && detection ? (
        <section className="logformat-panel">
          {detection.truncated ? <p className="logformat-note">Mẫu đã được cắt bớt còn 50 bản ghi.</p> : null}
          <fieldset>
            <legend>Định dạng nhận dạng được</legend>
            {detection.candidates.map((candidate) => (
              <label key={candidate.detector_id} className="logformat-candidate">
                <input
                  type="radio"
                  name="candidate"
                  checked={source.detector_id === candidate.detector_id}
                  onChange={() => chooseCandidate(candidate)}
                />
                {candidate.detector_id} — {Math.round(candidate.match_ratio * 100)}%
              </label>
            ))}
          </fieldset>
          <label htmlFor="logformat-parser">Parser</label>
          <select id="logformat-parser" value={draft.parser} onChange={(event) => update({ parser: event.target.value as ParserKind })}>
            {PARSERS.map((parser) => <option key={parser} value={parser}>{parser}</option>)}
          </select>
          {draft.parser === 'regexp' || draft.parser === 'pattern' ? (
            <>
              <label htmlFor="logformat-expression">Biểu thức parser</label>
              <textarea
                id="logformat-expression"
                rows={3}
                spellCheck={false}
                value={draft.parser_expression ?? ''}
                onChange={(event) => update({ parser_expression: event.target.value })}
              />
            </>
          ) : null}
          <label htmlFor="logformat-firstline">Dòng đầu bản ghi (gom log nhiều dòng; để trống nếu mỗi dòng là một bản ghi)</label>
          <input
            id="logformat-firstline"
            value={draft.multiline?.first_line_pattern ?? ''}
            onChange={(event) =>
              update({
                multiline: event.target.value
                  ? { first_line_pattern: event.target.value, max_lines: draft.multiline?.max_lines ?? 200 }
                  : null,
              })
            }
          />

          {detection.suggest_llm ? (
            <div className="logformat-llm" role="group" aria-label="Thử AI">
              <p>
                Không nhận dạng chắc chắn được định dạng. Có thể nhờ AI sinh regex: tối đa 10 bản ghi (đã che thông tin nhạy cảm)
                sẽ được gửi tới{' '}
                <strong>{llmTarget.data ? `${llmTarget.data.provider} / ${llmTarget.data.model}` : '…'}</strong>.
              </p>
              {llmTarget.data && !llmTarget.data.configured ? (
                <p>Chưa cấu hình mô hình AI. <Link to="/settings/ai">Cấu hình mô hình AI</Link></p>
              ) : null}
              <label>
                <input type="checkbox" checked={llmConsent} onChange={(event) => setLlmConsent(event.target.checked)} />
                Tôi đồng ý gửi mẫu log tới provider này
              </label>
              <button
                type="button"
                onClick={() => inferMutation.mutate()}
                disabled={!llmConsent || !llmTarget.data?.configured || inferMutation.isPending}
              >
                Thử AI
              </button>
              {inferMutation.isError ? <p role="alert">{(inferMutation.error as Error).message}</p> : null}
            </div>
          ) : null}

          {preview.isError ? <p role="alert">{(preview.error as Error).message}</p> : null}
          {preview.data ? (
            <>
              <p className="logformat-ratio">
                Khớp {preview.data.rows.length - preview.data.failed_indexes.length}/{preview.data.rows.length} bản ghi (
                {Math.round(preview.data.match_ratio * 100)}%)
              </p>
              <table className="logformat-table">
                <thead>
                  <tr><th>#</th><th>Bản ghi</th><th>Trường trích được</th></tr>
                </thead>
                <tbody>
                  {preview.data.rows.map((row) => (
                    <tr key={row.index} className={row.matched ? '' : 'is-failed'}>
                      <td>{row.index + 1}</td>
                      <td><pre>{records[row.index]}</pre></td>
                      <td>
                        {row.matched
                          ? Object.entries(row.fields).map(([name, value]) => (
                              <div key={name}><code>{name}</code> = {String(value)}</div>
                            ))
                          : <span>Không khớp</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          ) : null}
          <div className="logformat-actions">
            <button type="button" onClick={() => setStep(0)}>Quay lại</button>
            <button type="button" onClick={() => setStep(2)} disabled={!preview.data}>Tiếp</button>
          </div>
        </section>
      ) : null}

      {step === 2 && draft ? (
        <section className="logformat-panel">
          {SEMANTIC_FIELDS.map((semantic) => (
            <div key={semantic} className="logformat-mapping">
              <label htmlFor={`logformat-map-${semantic}`}>{SEMANTIC_LABELS[semantic]}</label>
              <select
                id={`logformat-map-${semantic}`}
                value={draft.field_mapping[semantic] ?? ''}
                onChange={(event) => {
                  const mapping = { ...draft.field_mapping };
                  if (event.target.value) mapping[semantic] = event.target.value;
                  else delete mapping[semantic];
                  update({ field_mapping: mapping });
                }}
              >
                <option value="">(không map)</option>
                {fieldOptions.map((name) => <option key={name} value={name}>{name}</option>)}
              </select>
            </div>
          ))}
          <label htmlFor="logformat-severity">Quy đổi mức độ (mỗi dòng: giá_trị=MỨC)</label>
          <textarea
            id="logformat-severity"
            rows={6}
            spellCheck={false}
            value={severityDraft}
            onChange={(event) => {
              setSeverityDraft(event.target.value);
              update({ severity_mapping: parseSeverityText(event.target.value) });
            }}
          />
          {preview.data ? (
            <table className="logformat-table">
              <thead>
                <tr><th>Thời gian</th><th>Mức độ</th><th>Nội dung</th></tr>
              </thead>
              <tbody>
                {preview.data.rows.slice(0, 5).map((row) => (
                  <tr key={row.index}>
                    <td>{row.semantic.timestamp}</td>
                    <td>{row.semantic.severity}</td>
                    <td><pre>{row.semantic.message}</pre></td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
          <div className="logformat-actions">
            <button type="button" onClick={() => setStep(1)}>Quay lại</button>
            <button type="button" onClick={() => setStep(3)}>Tiếp</button>
          </div>
        </section>
      ) : null}

      {step === 3 && draft ? (
        <section className="logformat-panel">
          {saved ? (
            <SnippetPanel logType={saved.log_type} services={saved.services} />
          ) : (
            <>
              <label htmlFor="logformat-logtype">Tên log_type (chữ, số, _ . -)</label>
              <input
                id="logformat-logtype"
                value={draft.log_type}
                disabled={mode === 'edit'}
                onChange={(event) => update({ log_type: event.target.value })}
              />
              <fieldset>
                <legend>Áp dụng cho service (RCA sẽ dùng profile này)</legend>
                {(knownServices.data?.items ?? []).map((service) => (
                  <label key={service}>
                    <input
                      type="checkbox"
                      checked={services.includes(service)}
                      onChange={(event) =>
                        setServices((current) =>
                          event.target.checked ? [...current, service] : current.filter((item) => item !== service),
                        )
                      }
                    />
                    {service}
                  </label>
                ))}
              </fieldset>
              {saveMutation.isError ? <p role="alert">{(saveMutation.error as Error).message}</p> : null}
              <div className="logformat-actions">
                <button type="button" onClick={() => setStep(2)}>Quay lại</button>
                <button type="button" onClick={() => saveMutation.mutate()} disabled={!draft.log_type || saveMutation.isPending}>
                  Lưu profile
                </button>
              </div>
            </>
          )}
        </section>
      ) : null}
    </div>
  );
}

function SnippetPanel({ logType, services }: { logType: string; services: string[] }) {
  const [service, setService] = useState(services[0] ?? '');
  const [environment, setEnvironment] = useState('production');
  const [target, setTarget] = useState<SnippetTarget>('alloy');
  const snippets = useQuery({
    queryKey: ['log-format-snippets', logType, service, environment],
    queryFn: () => fetchSnippets(logType, service, environment),
    enabled: Boolean(service && environment),
  });
  const text = snippets.data?.targets[target] ?? '';
  return (
    <div className="logformat-snippets">
      <p>Đã lưu <strong>{logType}</strong>. Cấu hình nguồn log để gửi về hệ thống:</p>
      <label htmlFor="logformat-snippet-service">Service</label>
      {services.length ? (
        <select id="logformat-snippet-service" value={service} onChange={(event) => setService(event.target.value)}>
          {services.map((item) => <option key={item} value={item}>{item}</option>)}
        </select>
      ) : (
        <input id="logformat-snippet-service" value={service} onChange={(event) => setService(event.target.value)} />
      )}
      <label htmlFor="logformat-snippet-env">Environment</label>
      <input id="logformat-snippet-env" value={environment} onChange={(event) => setEnvironment(event.target.value)} />
      <div role="tablist" aria-label="Đích kết nối">
        {SNIPPET_TARGETS.map((item) => (
          <button key={item} type="button" role="tab" aria-selected={item === target} onClick={() => setTarget(item)}>
            {SNIPPET_LABELS[item]}
          </button>
        ))}
      </div>
      {snippets.isError ? <p role="alert">{(snippets.error as Error).message}</p> : null}
      <pre className="logformat-code" role="tabpanel">{text}</pre>
      <button type="button" onClick={() => void navigator.clipboard?.writeText(text)} disabled={!text}>Sao chép</button>
      <p><Link to="/settings/log-formats">Về danh sách định dạng log</Link></p>
    </div>
  );
}
