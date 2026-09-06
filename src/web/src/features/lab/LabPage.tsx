import React, { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ArrowRight, Play, RotateCw } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge, type StatusBadgeTone } from '../../components/StatusBadge';
import { StatusSummary } from '../../components/StatusSummary';
import { Toolbar } from '../../components/Toolbar';
import { fetchLabReadiness, fetchLabRun, fetchLabScenarios, fetchLabSuites, startLabRun } from './api';
import { LabReadiness, LabRunReceipt, LabScenario } from '../../api/types';
import './lab.css';

const TERMINAL_RUN_STATES = ['COMPLETED', 'FAILED', 'TIMED_OUT', 'CANCELLED'];

type ProvenanceLabel = 'Fixture benchmark' | 'Telemetry-backed run';
type RunBadgeLabel = 'queued' | 'running' | 'completed' | 'failed';

function provenanceLabel(mode: string | undefined): ProvenanceLabel {
  return mode === 'telemetry' ? 'Telemetry-backed run' : 'Fixture benchmark';
}

function provenanceTone(mode: string | undefined): StatusBadgeTone {
  return mode === 'telemetry' ? 'warning' : 'info';
}

function runBadge(state: string): { label: RunBadgeLabel; tone: StatusBadgeTone } {
  const normalized = state.toUpperCase();
  if (normalized === 'QUEUED') return { label: 'queued', tone: 'info' };
  if (normalized === 'COMPLETED') return { label: 'completed', tone: 'success' };
  if (['FAILED', 'TIMED_OUT', 'CANCELLED'].includes(normalized)) return { label: 'failed', tone: 'danger' };
  return { label: 'running', tone: 'warning' };
}

function runPanelTitle(state: string | null, pollFailed: boolean): string {
  if (pollFailed) return 'Không tải được tiến trình';
  if (!state) return 'Đang theo dõi mô phỏng';
  const { label } = runBadge(state);
  if (label === 'failed') return 'Mô phỏng thất bại';
  if (label === 'completed') return 'Kích hoạt thành công';
  if (label === 'queued') return 'Mô phỏng đang chờ';
  return 'Đang chạy mô phỏng';
}

function severityTone(severity: string): StatusBadgeTone {
  if (severity === 'critical') return 'danger';
  if (severity === 'warning') return 'warning';
  return 'info';
}

function telemetryPrerequisites(
  scenario: LabScenario,
  environmentInput: string,
  readiness: LabReadiness | undefined,
) {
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
  const [selectedSuiteId, setSelectedSuiteId] = useState<string>('');
  const [selectedScenarioId, setSelectedScenarioId] = useState<string>('');
  const [selectedApp, setSelectedApp] = useState<string>('all');
  const [selectedMode, setSelectedMode] = useState<string>('all');
  const [environmentOverride, setEnvironmentOverride] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);
  const [runReceipt, setRunReceipt] = useState<LabRunReceipt | null>(null);
  const [runError, setRunError] = useState<string | null>(null);

  const { data: readiness } = useQuery({
    queryKey: ['lab-readiness'],
    queryFn: fetchLabReadiness,
    refetchInterval: 10_000,
  });

  const {
    data: activeRun,
    error: activeRunError,
    isError: isActiveRunError,
    refetch: refetchActiveRun,
  } = useQuery({
    queryKey: ['lab-run', runReceipt?.run_id],
    queryFn: () => fetchLabRun(runReceipt!.run_id),
    enabled: Boolean(runReceipt?.run_id && runReceipt.execution_mode === 'telemetry'),
    refetchInterval: (query) => {
      const state = query.state.data?.state;
      return state && TERMINAL_RUN_STATES.includes(state) ? false : 1500;
    },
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

  const appCategories = useMemo(
    () => ['all', ...Array.from(new Set(scenarios.map((scenario) => scenario.public_metadata.application)))],
    [scenarios],
  );

  const filteredScenarios = scenarios.filter((scenario) => {
    const appMatch = selectedApp === 'all' || scenario.public_metadata.application === selectedApp;
    const modeMatch = selectedMode === 'all' || scenario.execution_mode === selectedMode;
    return appMatch && modeMatch;
  });

  const currentScenario: LabScenario | undefined =
    filteredScenarios.find((scenario) => scenario.scenario_id === selectedScenarioId) ?? filteredScenarios[0];
  const environmentInput = environmentOverride ?? currentScenario?.public_metadata.environment ?? '';

  useEffect(() => {
    const visibleId = currentScenario?.scenario_id ?? '';
    if (selectedScenarioId === visibleId) return;
    setSelectedScenarioId(visibleId);
    setEnvironmentOverride(null);
  }, [currentScenario?.scenario_id, selectedScenarioId]);

  const prerequisites =
    currentScenario?.execution_mode === 'telemetry'
      ? telemetryPrerequisites(currentScenario, environmentInput, readiness)
      : [];
  const missingPrerequisite = prerequisites.some((item) => !item.met);
  const canStart =
    Boolean(currentScenario) &&
    !isSubmitting &&
    (currentScenario?.execution_mode === 'fixture' || !missingPrerequisite);

  const handleRetryCatalogue = () => {
    void refetchSuites();
    void refetchScenarios();
  };

  const handleStartRun = async () => {
    if (!currentScenario || !canStart) return;
    setIsSubmitting(true);
    setRunReceipt(null);
    setRunError(null);
    try {
      const receipt = await startLabRun({
        suite_id: currentScenario.suite_id,
        scenario_id: currentScenario.scenario_id,
        environment: environmentInput.trim() || undefined,
      });
      setRunReceipt(receipt);
    } catch (err) {
      setRunError((err as Error).message || 'Kích hoạt benchmark thất bại.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const isLoading = isSuitesLoading || (Boolean(activeSuiteId) && isScenariosLoading && scenarios.length === 0);
  const fetchError = suitesError || scenariosError;
  const isRefreshing = isSuitesFetching || isScenariosFetching;
  const fixtureCount = scenarios.filter((scenario) => scenario.execution_mode === 'fixture').length;
  const telemetryCount = scenarios.filter((scenario) => scenario.execution_mode === 'telemetry').length;
  const displayedRunState = activeRun?.state ?? (runReceipt?.execution_mode === 'fixture' ? 'COMPLETED' : runReceipt ? 'QUEUED' : null);
  const displayedRunMode = activeRun?.execution_mode ?? runReceipt?.execution_mode;
  const runBadgeView = displayedRunState ? runBadge(displayedRunState) : null;

  return (
    <div className="lab-page">
      <PageHeader
        eyebrow="Vận hành"
        title="Mô phỏng"
        description="Catalogue kịch bản kiểm thử có kiểm soát. Tách biệt fixture khỏi telemetry; kết quả fixture không phải bằng chứng production."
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
            { label: 'Kịch bản', value: scenarios.length },
            { label: 'Fixture', value: fixtureCount },
            { label: 'Telemetry', value: telemetryCount },
          ]}
        />
      </section>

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
              <StatusBadge tone={provenanceTone(displayedRunMode)}>{provenanceLabel(displayedRunMode)}</StatusBadge>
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
              <dl className="lab-run-transitions">
                {activeRun.transitions.map((transition) => (
                  <div className="lab-fact" key={`${transition.state}-${transition.at}`}>
                    <dt>{transition.state}</dt>
                    <dd className="mono">{new Date(transition.at).toLocaleTimeString()}</dd>
                  </div>
                ))}
              </dl>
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
                    setSelectedApp('all');
                    setSelectedMode('all');
                    setEnvironmentOverride(null);
                  }}
                >
                  {suites.map((suite) => (
                    <option key={suite.suite_id} value={suite.suite_id}>
                      {suite.name} ({suite.scenario_count})
                    </option>
                  ))}
                </select>
              </div>
            ) : null}
            <div className="lab-field">
              <label htmlFor="lab-app-filter">Ứng dụng</label>
              <select
                id="lab-app-filter"
                className="select"
                aria-label="Lọc theo ứng dụng"
                value={selectedApp}
                onChange={(event) => setSelectedApp(event.target.value)}
              >
                {appCategories.map((app) => (
                  <option key={app} value={app}>
                    {app === 'all' ? 'Tất cả ứng dụng' : app}
                  </option>
                ))}
              </select>
            </div>
            <div className="lab-field">
              <label htmlFor="lab-mode-filter">Chế độ</label>
              <select
                id="lab-mode-filter"
                className="select"
                aria-label="Lọc theo chế độ"
                value={selectedMode}
                onChange={(event) => setSelectedMode(event.target.value)}
              >
                <option value="all">Mọi chế độ</option>
                <option value="fixture">Fixture</option>
                <option value="telemetry">Telemetry</option>
              </select>
            </div>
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

        {!isLoading && !fetchError && filteredScenarios.length === 0 ? (
          <StatePanel
            state="empty"
            title="Không có kịch bản"
            description="Catalogue hiện trống hoặc bộ lọc không khớp kịch bản nào."
          />
        ) : null}

        {!isLoading && !fetchError && filteredScenarios.length > 0 ? (
          <div className="lab-layout">
            <ul className="lab-scenario-list" aria-label="Danh sách kịch bản">
              {filteredScenarios.map((scenario) => {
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
                        <StatusBadge tone={provenanceTone(scenario.execution_mode)}>
                          {provenanceLabel(scenario.execution_mode)}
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
                      <dt>Chế độ thực thi</dt>
                      <dd className="mono">{currentScenario.execution_mode}</dd>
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
                  </dl>

                  {currentScenario.execution_mode === 'telemetry' ? (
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
                          description="Kịch bản telemetry cần ứng dụng đã đăng ký và môi trường thực thi trước khi kích hoạt."
                        />
                      ) : null}
                    </section>
                  ) : null}

                  <div className="lab-run-control">
                    <div className="lab-run-row">
                      <div className="lab-field">
                        <label htmlFor="lab-env-input">Môi trường thực thi</label>
                        <input
                          id="lab-env-input"
                          aria-label="Môi trường thực thi"
                          className="select"
                          value={environmentInput}
                          onChange={(event) => setEnvironmentOverride(event.target.value)}
                          placeholder="ví dụ staging"
                        />
                      </div>
                      <button
                        type="button"
                        className="button button-primary"
                        onClick={handleStartRun}
                        disabled={!canStart}
                      >
                        {isSubmitting ? <RotateCw size={15} className="is-spinning" /> : <Play size={15} />}
                        <span>{isSubmitting ? 'Đang kích hoạt…' : 'Kích hoạt benchmark'}</span>
                      </button>
                    </div>
                    <p className="lab-run-note">
                      {currentScenario.execution_mode === 'telemetry'
                        ? 'Telemetry-backed run chờ tín hiệu từ Prometheus và Alertmanager. Không tạo cảnh báo giả.'
                        : 'Fixture benchmark tạo chứng cứ chuẩn hóa. Kết quả không phải bằng chứng production.'}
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
