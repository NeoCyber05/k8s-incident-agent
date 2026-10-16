import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import { ArrowRight, MessageSquareText, Play, RotateCw, ShieldCheck } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge, type StatusBadgeTone } from '../../components/StatusBadge';
import { StatusSummary } from '../../components/StatusSummary';
import { Toolbar } from '../../components/Toolbar';
import {
  fetchActiveLabRuns,
  fetchLabReadiness,
  fetchLabRun,
  fetchLabScenarios,
  fetchLabSuites,
  fetchScenarioReadiness,
  cancelLabRun,
  startLabRun,
} from './api';
import { LabDomain, LabProgressEvent, LabReadiness, LabRun, LabRunReceipt, LabScenario, LabSuite } from '../../api/types';
import {
  resolveIdempotencyKey,
  scenarioKeyOf,
  sourceLabel,
  sourceLabelTone,
  type IdempotencyState,
} from './demoModel';
import { ScenarioStory } from './ScenarioStory';
import { RunTimeline } from './RunTimeline';
import { RunEvidence } from './RunEvidence';
import './lab.css';

const TERMINAL_RUN_STATES = ['COMPLETED', 'FAILED', 'TIMED_OUT', 'CANCELLED'];
const HELD_RUN_STATE = 'AWAITING_MANUAL_RECOVERY';

function getSuiteDomain(suite?: LabSuite): LabDomain {
  if (!suite) return 'cloud';
  if (suite.domain) return suite.domain;
  if (suite.suite_id.includes('iot') || suite.suite_id.includes('predictive')) return 'iot';
  return 'cloud';
}

type RunBadgeLabel = 'queued' | 'running' | 'held' | 'completed' | 'failed';

function runBadge(state: string): { label: RunBadgeLabel; tone: StatusBadgeTone } {
  const normalized = state.toUpperCase();
  if (normalized === 'QUEUED') return { label: 'queued', tone: 'info' };
  if (normalized === HELD_RUN_STATE) return { label: 'held', tone: 'warning' };
  if (normalized === 'COMPLETED') return { label: 'completed', tone: 'success' };
  if (['FAILED', 'TIMED_OUT', 'CANCELLED'].includes(normalized)) return { label: 'failed', tone: 'danger' };
  return { label: 'running', tone: 'warning' };
}

function runPanelTitle(state: string | null, pollFailed: boolean): string {
  if (pollFailed) return 'Không tải được tiến trình';
  if (!state) return 'Đang theo dõi mô phỏng';
  if (state === 'WAITING_FOR_TARGET') return 'Đang chờ thiết bị hoặc dịch vụ sẵn sàng';
  if (state === 'VERIFYING_BASELINE') return 'Đang kiểm tra dữ liệu ban đầu';
  if (['RECOVERING', 'VERIFYING_RECOVERY'].includes(state)) return 'Đang dừng và khôi phục mô phỏng';
  const { label } = runBadge(state);
  if (label === 'failed') return 'Mô phỏng thất bại';
  if (label === 'completed') return 'Kích hoạt thành công';
  if (label === 'queued') return 'Mô phỏng đang chờ';
  if (label === 'held') return 'Lỗi đang được giữ để điều tra';
  return 'Đang chạy mô phỏng';
}

function holdDeadline(run: LabRun): Date | null {
  const heldAt = run.transitions[run.transitions.length - 1]?.at;
  if (!heldAt || run.manual_hold_seconds == null) return null;
  return new Date(new Date(heldAt).getTime() + run.manual_hold_seconds * 1000);
}

function severityTone(severity: string): StatusBadgeTone {
  if (severity === 'critical') return 'danger';
  if (severity === 'warning') return 'warning';
  return 'info';
}

interface PrerequisiteItem {
  id: string;
  label: string;
  value: string;
  met: boolean;
}

function telemetryPrerequisites(
  scenario: LabScenario,
  environmentInput: string,
  readiness: LabReadiness | undefined,
): PrerequisiteItem[] {
  const applicationId = scenario.application_id?.trim() ?? '';
  const environment = environmentInput.trim();
  return [
    {
      id: 'application',
      label: 'Ứng dụng đã đăng ký',
      value: applicationId || 'Chưa đăng ký',
      met: Boolean(applicationId),
    },
    {
      id: 'environment',
      label: 'Môi trường thực thi',
      value: environment || 'Chưa nhập',
      met: Boolean(environment),
    },
    {
      id: 'runtime',
      label: 'AIOpsLab runtime',
      value: readiness?.runtime ? 'Sẵn sàng' : 'Không kết nối được',
      met: Boolean(readiness?.runtime),
    },
    {
      id: 'kubernetes',
      label: 'Cụm Kubernetes',
      value: readiness?.kubernetes ? 'Sẵn sàng' : 'Chưa sẵn sàng',
      met: Boolean(readiness?.kubernetes),
    },
  ];
}

export const LabPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const [selectedSuiteId, setSelectedSuiteId] = useState<string>('');
  const [selectedScenarioId, setSelectedScenarioId] = useState<string>('');
  const [environmentOverride, setEnvironmentOverride] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);
  const [runReceipt, setRunReceipt] = useState<LabRunReceipt | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const [manualInvestigation, setManualInvestigation] = useState<boolean>(false);
  const [isStopping, setIsStopping] = useState<boolean>(false);
  const [stopError, setStopError] = useState<string | null>(null);
  const idempotencyRef = useRef<IdempotencyState | null>(null);

  const runIdFromUrl = searchParams.get('run');

  const { data: readiness } = useQuery({
    queryKey: ['lab-readiness'],
    queryFn: fetchLabReadiness,
    refetchInterval: 10_000,
  });

  const {
    data: suitesData,
    isLoading: isSuitesLoading,
    error: suitesError,
    refetch: refetchSuites,
    isFetching: isSuitesFetching,
  } = useQuery({
    queryKey: ['lab-suites'],
    queryFn: fetchLabSuites,
  });

  const suites = suitesData?.items ?? [];
  const activeSuiteId = selectedSuiteId || suites[0]?.suite_id || '';
  const activeSuite = suites.find((suite) => suite.suite_id === activeSuiteId) ?? suites[0];
  const domain: LabDomain = getSuiteDomain(activeSuite);

  const { data: activeRunsData, error: activeRunsError, refetch: refetchActiveRuns } = useQuery({
    queryKey: ['lab-runs-active'],
    queryFn: () => fetchActiveLabRuns(),
    refetchInterval: 1500,
  });

  const trackedRunId = runIdFromUrl
    ?? (runReceipt ? runReceipt.run_id : activeRunsData?.items.find((run) => (run.domain ?? 'cloud') === domain)?.run_id);

  const {
    data: activeRun,
    error: activeRunError,
    isError: isActiveRunError,
    refetch: refetchActiveRun,
  } = useQuery({
    queryKey: ['lab-run', trackedRunId],
    queryFn: () => fetchLabRun(trackedRunId!),
    enabled: Boolean(trackedRunId),
    refetchInterval: (query) => {
      const state = query.state.data?.state;
      return state && TERMINAL_RUN_STATES.includes(state) && !query.state.data?.cleanup_required ? false : 1500;
    },
  });

  const {
    data: scenariosData,
    isLoading: isScenariosLoading,
    error: scenariosError,
    refetch: refetchScenarios,
    isFetching: isScenariosFetching,
  } = useQuery({
    queryKey: ['lab-scenarios', activeSuiteId],
    queryFn: () => fetchLabScenarios(activeSuiteId || undefined),
    enabled: Boolean(activeSuiteId),
  });

  const scenarios = scenariosData?.items ?? [];
  // Only telemetry scenarios are displayed and runnable; fixtures are excluded
  const activeScenarios = useMemo(
    () => scenarios.filter((scenario) => scenario.execution_mode === 'telemetry'),
    [scenarios],
  );

  const currentScenario: LabScenario | undefined =
    activeScenarios.find((scenario) => scenario.scenario_id === selectedScenarioId) ?? activeScenarios[0];
  const environmentInput = environmentOverride ?? currentScenario?.public_metadata.environment ?? '';

  useEffect(() => {
    const visibleId = currentScenario?.scenario_id ?? '';
    if (selectedScenarioId === visibleId) return;
    setSelectedScenarioId(visibleId);
    setEnvironmentOverride(null);
  }, [currentScenario?.scenario_id, selectedScenarioId]);

  const { data: scenarioReadinessData } = useQuery({
    queryKey: ['lab-scenario-readiness', domain, currentScenario?.suite_id, currentScenario?.scenario_id],
    queryFn: () => fetchScenarioReadiness({
      domain,
      suiteId: currentScenario!.suite_id,
      scenarioId: currentScenario!.scenario_id,
    }),
    enabled: Boolean(currentScenario) && domain === 'iot',
  });

  const isIotScenario = domain === 'iot';
  const iotReadinessLoading = isIotScenario && scenarioReadinessData === undefined;

  const prerequisites: PrerequisiteItem[] = !currentScenario
    ? []
    : isIotScenario
      ? (scenarioReadinessData?.checks ?? []).map((check) => ({
          id: check.key,
          label: check.key,
          value: check.message,
          met: check.met,
        }))
      : telemetryPrerequisites(currentScenario, environmentInput, readiness);

  const missingPrerequisite = prerequisites.some((item) => !item.met);
  const unfinishedRun = activeRun && (!TERMINAL_RUN_STATES.includes(activeRun.state) || activeRun.cleanup_required)
    ? activeRun : null;
  const simulatorOwner = activeRunsData?.items.find((run) => run.domain === 'iot');
  const stopRun = simulatorOwner?.cleanup_required ? simulatorOwner
    : activeRunsData?.items.find((run) => (run.domain ?? 'cloud') === domain) ?? simulatorOwner ?? unfinishedRun;
  const stopping = Boolean(stopRun && !TERMINAL_RUN_STATES.includes(stopRun.state)
    && (['RECOVERING', 'VERIFYING_RECOVERY'].includes(stopRun.state) || stopRun.recovery_requested));
  const ownershipError = (activeRunsError as Error | null)?.message || activeRunsData?.simulator_error;
  const simulatorBusy = isIotScenario && Boolean(!activeRunsData || ownershipError || simulatorOwner || unfinishedRun?.domain === 'iot');
  const canStart =
    Boolean(currentScenario) &&
    !isSubmitting &&
    !missingPrerequisite &&
    !iotReadinessLoading &&
    !simulatorBusy;

  const handleRetryCatalogue = () => {
    void refetchSuites();
    void refetchScenarios();
  };

  const handleStartRun = async (scenario: LabScenario | undefined = currentScenario, selectedEnvironment = environmentInput) => {
    if (!scenario || isSubmitting || simulatorBusy) return;
    setIsSubmitting(true);
    setRunReceipt(null);

    const scenarioKey = scenarioKeyOf(scenario);
    const isRetryOfSameScenario = Boolean(runError) && idempotencyRef.current?.scenarioKey === scenarioKey;
    const previousRunCleanedUp = !activeRun || TERMINAL_RUN_STATES.includes(activeRun.state);
    const resolvedIdempotency = resolveIdempotencyKey(idempotencyRef.current, scenarioKey, {
      retry: isRetryOfSameScenario,
      previousRunCleanedUp,
    });
    idempotencyRef.current = resolvedIdempotency;

    setRunError(null);
    try {
      const receipt = await startLabRun({
        suite_id: scenario.suite_id,
        scenario_id: scenario.scenario_id,
        environment: selectedEnvironment.trim() || undefined,
        idempotency_key: resolvedIdempotency.key,
        ...(manualInvestigation ? { manual_investigation: true } : { hold_for_demo: true }),
      });
      setRunReceipt(receipt);
      const next = new URLSearchParams(searchParams);
      next.set('run', receipt.run_id);
      setSearchParams(next);
    } catch (err) {
      setRunError((err as Error).message || 'Kích hoạt benchmark thất bại.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleStop = async (runId: string) => {
    if (isStopping || stopping) return;
    setIsStopping(true);
    setStopError(null);
    try {
      await cancelLabRun(runId);
      if (trackedRunId) await refetchActiveRun();
      await refetchActiveRuns();
    } catch (err) {
      setStopError((err as Error).message || 'Không gửi được yêu cầu dừng mô phỏng.');
    } finally {
      setIsStopping(false);
    }
  };

  const isLoading = isSuitesLoading || (Boolean(activeSuiteId) && isScenariosLoading && scenarios.length === 0);
  const fetchError = suitesError || scenariosError;
  const isRefreshing = isSuitesFetching || isScenariosFetching;
  const displayedRunState = activeRun?.state ?? (runReceipt ? 'QUEUED' : null);
  const runBadgeView = displayedRunState ? runBadge(displayedRunState) : null;
  const runProvenance = activeRun
    ? { execution_mode: activeRun.execution_mode, domain: activeRun.domain }
    : runReceipt
      ? { execution_mode: runReceipt.execution_mode, domain: currentScenario?.domain }
      : null;
  const progressEvents: LabProgressEvent[] = activeRun?.progress ?? activeRun?.progress_events ?? [];
  const baselineObservation = activeRun?.observations?.baseline ?? activeRun?.baseline_observation ?? null;
  const currentObservation = activeRun?.observations?.current ?? activeRun?.current_observation ?? null;
  const hasObservations = Boolean(baselineObservation || currentObservation);

  const cloudSuites = suites.filter((s) => getSuiteDomain(s) === 'cloud');
  const iotSuites = suites.filter((s) => getSuiteDomain(s) === 'iot');

  return (
    <div className="lab-page">
      <PageHeader
        title="Mô phỏng"
        actions={
          <button
            type="button"
            className="button button-icon"
            onClick={handleRetryCatalogue}
            disabled={isRefreshing}
            aria-label="Làm mới danh mục"
          >
            <RotateCw size={15} className={isRefreshing ? 'is-spinning' : ''} />
          </button>
        }
      />

      <section aria-label="Tóm tắt mô phỏng">
        <StatusSummary
          items={[
            { label: 'Bộ mô phỏng', value: suites.length },
            { label: 'Kịch bản khả dụng', value: activeScenarios.length },
          ]}
        />
      </section>

      {ownershipError ? (
        <StatePanel state="error" title="Không kiểm tra được phiên mô phỏng" description={ownershipError}
          action={<button type="button" className="button" onClick={() => void refetchActiveRuns()}>Thử lại</button>} />
      ) : null}

      {stopRun ? (
        <section className="lab-run-panel" aria-label="Điều khiển mô phỏng">
          <p className="lab-run-copy">
            {stopRun.cleanup_required ? 'Phiên còn giữ simulator, cần khôi phục trước khi chạy tiếp.' : 'Phiên mô phỏng đang hoạt động.'}
            {' '}Kịch bản: {stopRun.scenario_id}. Run ID: <code className="mono">{stopRun.run_id}</code>
          </p>
          <div className="lab-run-actions">
            <button type="button" className="button button-sm" onClick={() => void handleStop(stopRun.run_id)} disabled={isStopping || stopping}>
              {isStopping || stopping ? <RotateCw size={13} className="is-spinning" /> : <ShieldCheck size={13} />}
              Dừng mô phỏng
            </button>
            {stopRun.run_id !== trackedRunId ? (
              <Link className="button button-ghost button-sm" to={`?run=${encodeURIComponent(stopRun.run_id)}`}>Xem phiên đang giữ simulator</Link>
            ) : null}
          </div>
          {isStopping || stopping ? <p className="lab-run-copy" role="status">Đang khôi phục và kiểm tra telemetry trước khi giải phóng phiên…</p> : null}
          {stopError ? <StatePanel state="error" title="Không dừng được mô phỏng — hãy thử lại" description={stopError} /> : null}
        </section>
      ) : null}

      {(runReceipt || activeRun || isActiveRunError) && (
        <section className="lab-run-panel" aria-label="Tiến trình mô phỏng" role="status">
          <div className="lab-run-head">
            <div>
              <p className="lab-detail-kicker">Tiến trình chạy</p>
              <h2>{runPanelTitle(displayedRunState, isActiveRunError)}</h2>
            </div>
            <div className="lab-run-badges">
              {runBadgeView && !isActiveRunError ? (
                <StatusBadge tone={runBadgeView.tone}>{runBadgeView.label}</StatusBadge>
              ) : null}
              {runProvenance ? (
                <StatusBadge tone={sourceLabelTone(sourceLabel(runProvenance))}>
                  {sourceLabel(runProvenance)}
                </StatusBadge>
              ) : null}
            </div>
          </div>
          {runReceipt ? (
            <p className="lab-run-copy">
              {runReceipt.message} (Run ID: <code className="mono">{runReceipt.run_id}</code>)
            </p>
          ) : null}
          {isActiveRunError ? (
            <StatePanel
              state="error"
              title="Không tải được tiến trình"
              description={(activeRunError as Error).message}
              action={
                <button type="button" className="button" onClick={() => void refetchActiveRun()}>
                  Thử lại
                </button>
              }
            />
          ) : null}
          {activeRun ? (
            <>
              <p className="lab-run-copy">Khôi phục: {activeRun.recovery_status}</p>
              {progressEvents.length > 0 ? <RunTimeline events={progressEvents} /> : null}
              {hasObservations || activeRun.prediction_evidence ? (
                <RunEvidence
                  baseline={baselineObservation}
                  current={currentObservation}
                  prediction={activeRun.prediction_evidence}
                />
              ) : null}
              <dl className="lab-run-transitions">
                {activeRun.transitions.slice(-12).map((transition) => (
                  <div className="lab-fact" key={`${transition.state}-${transition.at}`}>
                    <dt>{transition.state}</dt>
                    <dd className="mono">{new Date(transition.at).toLocaleTimeString()}</dd>
                  </div>
                ))}
              </dl>
              {activeRun.state === HELD_RUN_STATE ? (
                <div className="lab-held-run">
                  <p className="lab-run-copy">
                    Lỗi vẫn đang hoạt động trên <code className="mono">{activeRun.namespace}</code>. RCA tự động đã
                    tắt. Hãy tự điều tra với Trợ lý AI, rồi khôi phục khi xong.
                    {holdDeadline(activeRun)
                      ? ` Nếu chưa khôi phục, hệ thống sẽ tự khôi phục lúc ${holdDeadline(activeRun)!.toLocaleTimeString()}.`
                      : null}
                  </p>
                  <div className="lab-run-actions">
                    <Link
                      className="button button-sm"
                      to={`/assistant?target=${encodeURIComponent(activeRun.application_id)}`}
                    >
                      <MessageSquareText size={13} /> Điều tra với Trợ lý AI
                    </Link>
                    {activeRun.alert_id ? (
                      <Link className="button button-ghost button-sm" to={`/alerts/${encodeURIComponent(activeRun.alert_id)}`}>
                        Xem cảnh báo <ArrowRight size={13} />
                      </Link>
                    ) : null}
                  </div>
                </div>
              ) : null}
              {activeRun.failure_code ? (
                <StatePanel state="error" title="Chạy mô phỏng thất bại" description={activeRun.failure_code} />
              ) : null}
            </>
          ) : null}
          <div className="lab-run-actions">
            <Link to="/" className="button button-ghost button-sm">
              Xem danh sách sự cố <ArrowRight size={13} />
            </Link>
            {activeRun ? (
              <Link className="button button-ghost button-sm" to="/dashboard">
                Mở dashboard <ArrowRight size={13} />
              </Link>
            ) : null}
          </div>
        </section>
      )}

      {runError ? (
        <StatePanel state="error" title="Không kích hoạt được mô phỏng" description={runError} />
      ) : null}

      <section className="lab-catalogue" aria-label="Danh mục kịch bản mô phỏng">
        <Toolbar>
          <div className="lab-filters">
            {suites.length > 0 ? (
              <div className="lab-field">
                <label htmlFor="lab-suite-filter">Bộ mô phỏng</label>
                <select
                  id="lab-suite-filter"
                  className="select"
                  aria-label="Chọn bộ mô phỏng"
                  value={activeSuiteId}
                  onChange={(event) => {
                    setSelectedSuiteId(event.target.value);
                    setSelectedScenarioId('');
                    setEnvironmentOverride(null);
                  }}
                >
                  {cloudSuites.length > 0 && iotSuites.length > 0 ? (
                    <>
                      <optgroup label="Cloud Services">
                        {cloudSuites.map((suite) => (
                          <option key={suite.suite_id} value={suite.suite_id}>
                            {suite.name} ({suite.scenario_count})
                          </option>
                        ))}
                      </optgroup>
                      <optgroup label="Hạ tầng IoT">
                        {iotSuites.map((suite) => (
                          <option key={suite.suite_id} value={suite.suite_id}>
                            {suite.name} ({suite.scenario_count})
                          </option>
                        ))}
                      </optgroup>
                    </>
                  ) : (
                    suites.map((suite) => (
                      <option key={suite.suite_id} value={suite.suite_id}>
                        {suite.name} ({suite.scenario_count})
                      </option>
                    ))
                  )}
                </select>
              </div>
            ) : null}
          </div>
        </Toolbar>

        {isLoading && !fetchError ? (
          <StatePanel
            state="loading"
            title="Đang tải danh mục mô phỏng"
            description="Đang nạp danh mục kịch bản và cấu hình benchmark."
          />
        ) : null}

        {fetchError ? (
          <StatePanel
            state="error"
            title="Lỗi tải danh mục mô phỏng"
            description={(fetchError as Error).message}
            action={
              <button type="button" className="button" onClick={handleRetryCatalogue}>
                Thử lại
              </button>
            }
          />
        ) : null}

        {!isLoading && !fetchError && activeScenarios.length === 0 ? (
          <StatePanel
            state="empty"
            title="Không có kịch bản"
            description="Catalogue hiện trống hoặc không có kịch bản khả dụng nào."
          />
        ) : null}

        {!isLoading && !fetchError && activeScenarios.length > 0 ? (
          <div className="lab-layout">
            <ul className="lab-scenario-list" aria-label="Danh sách kịch bản">
              {activeScenarios.map((scenario) => {
                const isSelected = currentScenario?.scenario_id === scenario.scenario_id;
                return (
                  <li key={scenario.scenario_id}>
                    <button
                      type="button"
                      aria-pressed={isSelected}
                      className="lab-scenario-item"
                      onClick={() => {
                        setSelectedScenarioId(scenario.scenario_id);
                        setEnvironmentOverride(null);
                      }}
                    >
                      <div className="lab-item-head">
                        <strong>{scenario.public_metadata.name}</strong>
                        <StatusBadge tone={sourceLabelTone(sourceLabel(scenario))}>
                          {sourceLabel(scenario)}
                        </StatusBadge>
                      </div>
                      <span className="lab-item-meta">
                        {scenario.public_metadata.problem_id} · {scenario.public_metadata.fault_type}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>

            <div className="lab-scenario-detail">
              {currentScenario ? (
                <>
                  <div className="lab-detail-head">
                    <div>
                      <p className="lab-detail-kicker">
                        {currentScenario.public_metadata.application} / {currentScenario.public_metadata.phase}
                      </p>
                      <h2>{currentScenario.public_metadata.name}</h2>
                    </div>
                    <StatusBadge tone={severityTone(currentScenario.public_metadata.severity)}>
                      {currentScenario.public_metadata.severity}
                    </StatusBadge>
                  </div>

                  <p className="lab-intent">{currentScenario.public_metadata.description}</p>

                  <dl className="lab-facts">
                    <div className="lab-fact">
                      <dt>Dịch vụ bị ảnh hưởng</dt>
                      <dd className="mono">{currentScenario.public_metadata.service}</dd>
                    </div>
                    <div className="lab-fact">
                      <dt>Loại lỗi</dt>
                      <dd className="mono">{currentScenario.public_metadata.fault_type}</dd>
                    </div>
                    <div className="lab-fact">
                      <dt>Tín hiệu</dt>
                      <dd className="mono">{currentScenario.signal_family}</dd>
                    </div>
                    <div className="lab-fact">
                      <dt>Nhật ký</dt>
                      <dd className="mono">{currentScenario.log_type ?? 'None'}</dd>
                    </div>
                    <div className="lab-fact">
                      <dt>Problem ID</dt>
                      <dd className="mono">{currentScenario.public_metadata.problem_id}</dd>
                    </div>
                    <div className="lab-fact">
                      <dt>Nguồn dữ liệu</dt>
                      <dd>
                        <StatusBadge tone={sourceLabelTone(sourceLabel(currentScenario))}>
                          {sourceLabel(currentScenario)}
                        </StatusBadge>
                      </dd>
                    </div>
                  </dl>

                  {currentScenario.explanation ? <ScenarioStory explanation={currentScenario.explanation} /> : null}

                  <section className="lab-prerequisites" aria-label="Điều kiện tiên quyết">
                    <h3>Điều kiện tiên quyết</h3>
                    <dl className="lab-prerequisite-list">
                      {prerequisites.map((item) => (
                        <div className="lab-prerequisite" key={item.id}>
                          <dt>{item.label}</dt>
                          <dd>
                            {item.value}{' '}
                            <StatusBadge tone={item.met ? 'success' : 'warning'}>
                              {item.met ? 'Sẵn sàng' : 'Thiếu'}
                            </StatusBadge>
                          </dd>
                        </div>
                      ))}
                    </dl>
                    {missingPrerequisite ? (
                      <StatePanel
                        state="insufficient"
                        title="Thiếu điều kiện tiên quyết"
                        description={
                          isIotScenario
                            ? 'Kịch bản IoT cần bộ mô phỏng ITS và các thiết bị liên quan sẵn sàng trước khi kích hoạt.'
                            : 'Kịch bản cần ứng dụng đã đăng ký và môi trường thực thi trước khi kích hoạt.'
                        }
                      />
                    ) : null}
                  </section>

                  <div className="lab-run-control">
                    <label className="lab-manual-toggle">
                      <input
                        type="checkbox"
                        checked={manualInvestigation}
                        onChange={(event) => setManualInvestigation(event.target.checked)}
                      />
                      <span>Điều tra thủ công: giữ lỗi, không chạy RCA tự động</span>
                    </label>
                    <div className="lab-run-row">
                      <button
                        type="button"
                        className="button button-primary"
                        onClick={() => void handleStartRun()}
                        disabled={!canStart}
                      >
                        {isSubmitting ? <RotateCw size={15} className="is-spinning" /> : <Play size={15} />}
                        <span>{isSubmitting ? 'Đang inject…' : 'Inject kịch bản này'}</span>
                      </button>
                    </div>
                    <p className="lab-run-note">
                      Mô phỏng kích hoạt tín hiệu thời gian thực từ Prometheus và Alertmanager. Không tạo cảnh báo giả.
                    </p>
                  </div>
                </>
              ) : (
                <StatePanel
                  state="empty"
                  title="Chưa chọn kịch bản"
                  description="Chọn một kịch bản từ danh mục để xem chi tiết và kích hoạt."
                />
              )}
            </div>
          </div>
        ) : null}
      </section>
    </div>
  );
};
