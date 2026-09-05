import React, { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Filter,
  Layers,
  Play,
  RotateCw,
} from 'lucide-react';
import { fetchLabRun, fetchLabScenarios, fetchLabSuites, startLabRun } from './api';
import { LabRunReceipt, LabScenario } from '../../api/types';

export const LabPage: React.FC = () => {
  const [selectedSuiteId, setSelectedSuiteId] = useState<string>('');
  const [selectedScenarioId, setSelectedScenarioId] = useState<string>('');
  const [selectedApp, setSelectedApp] = useState<string>('all');
  const [environmentInput, setEnvironmentInput] = useState<string>('');
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);
  const [runReceipt, setRunReceipt] = useState<LabRunReceipt | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const { data: activeRun } = useQuery({
    queryKey: ['lab-run', runReceipt?.run_id],
    queryFn: () => fetchLabRun(runReceipt!.run_id),
    enabled: Boolean(runReceipt?.run_id && runReceipt.execution_mode === 'telemetry'),
    refetchInterval: (query) => {
      const state = query.state.data?.state;
      return state && ['COMPLETED', 'FAILED', 'TIMED_OUT', 'CANCELLED'].includes(state) ? false : 1500;
    },
  });

  const {
    data: suitesData,
    isLoading: isSuitesLoading,
    error: suitesError,
  } = useQuery({
    queryKey: ['lab-suites'],
    queryFn: fetchLabSuites,
  });

  const suites = suitesData?.items ?? [];

  useEffect(() => {
    if (suites.length > 0 && !selectedSuiteId) {
      setSelectedSuiteId(suites[0].suite_id);
    }
  }, [suites, selectedSuiteId]);

  const {
    data: scenariosData,
    isLoading: isScenariosLoading,
    error: scenariosError,
    refetch: refetchScenarios,
  } = useQuery({
    queryKey: ['lab-scenarios', selectedSuiteId],
    queryFn: () => fetchLabScenarios(selectedSuiteId || undefined),
    enabled: Boolean(selectedSuiteId),
  });

  const scenarios = scenariosData?.items ?? [];

  useEffect(() => {
    if (scenarios.length > 0) {
      const exists = scenarios.some((s) => s.scenario_id === selectedScenarioId);
      if (!exists) {
        setSelectedScenarioId(scenarios[0].scenario_id);
      }
    } else {
      setSelectedScenarioId('');
    }
  }, [scenarios, selectedScenarioId]);

  const appCategories = ['all', ...Array.from(new Set(scenarios.map((s) => s.public_metadata.application)))];
  const filteredScenarios = scenarios.filter(
    (scenario) => selectedApp === 'all' || scenario.public_metadata.application === selectedApp
  );

  const currentScenario: LabScenario | undefined =
    scenarios.find((s) => s.scenario_id === selectedScenarioId) ?? filteredScenarios[0];

  useEffect(() => {
    if (currentScenario) {
      setEnvironmentInput(currentScenario.public_metadata.environment);
    }
  }, [currentScenario?.scenario_id, currentScenario?.public_metadata.environment]);

  const handleStartRun = async () => {
    if (!currentScenario) return;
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

  const isLoading = isSuitesLoading || (isScenariosLoading && scenarios.length === 0);
  const fetchError = suitesError || scenariosError;

  return (
    <div className="lab-workspace">
      <section className="triage-strip" aria-labelledby="lab-triage-title">
        <div className="triage-lead">
          <p className="eyebrow">Catalogue thử nghiệm có kiểm soát</p>
          <h2 id="lab-triage-title">Trung tâm mô phỏng</h2>
          <p>
            Môi trường kiểm thử có kiểm soát cho hệ thống AIOps. Sinh chứng cứ đo kiểm chuẩn hóa,
            hỗ trợ nhiều bộ benchmark và định dạng log mà không ảnh hưởng tới incident production.
          </p>
        </div>
        <div className="metric" data-tone="info">
          <span className="metric-label">Bộ mô phỏng</span>
          <strong className="metric-value">{suites.length}</strong>
        </div>
        <div className="metric" data-tone="warning">
          <span className="metric-label">Kịch bản có sẵn</span>
          <strong className="metric-value">{scenarios.length}</strong>
        </div>
        <div className="metric" data-tone="success">
          <span className="metric-label">Ứng dụng mẫu</span>
          <strong className="metric-value">{Math.max(0, appCategories.length - 1)}</strong>
        </div>
      </section>

      {runReceipt && (
        <div className="notice" data-tone="success" role="status">
          <div className="notice-copy">
            <CheckCircle2 size={16} />
            <span>
              <strong>Kích hoạt thành công:</strong> {runReceipt.message} (Run ID:{' '}
              <code className="mono">{runReceipt.run_id}</code>, Mode: {runReceipt.execution_mode})
            </span>
          </div>
          <Link to="/" className="button button-ghost button-sm">
            Xem danh sách sự cố <ArrowRight size={13} />
          </Link>
        </div>
      )}

      {activeRun && (
        <section className="data-panel" aria-label="Tiến trình benchmark">
          <div className="section-title-row">
            <div><p className="eyebrow">Real telemetry lifecycle</p><h3>{activeRun.state}</h3></div>
            <span className="badge badge-square" data-tone={activeRun.failure_code ? 'danger' : 'info'}>
              Recovery: {activeRun.recovery_status}
            </span>
          </div>
          <div className="scenario-facts">
            {activeRun.transitions.map((transition) => (
              <div className="fact" key={`${transition.state}-${transition.at}`}>
                <b>{transition.state}</b>
                <span className="mono">{new Date(transition.at).toLocaleTimeString()}</span>
              </div>
            ))}
          </div>
          {activeRun.failure_code && <div className="error-panel">{activeRun.failure_code}</div>}
          <Link className="button button-ghost button-sm" to={`/dashboard?application_id=${activeRun.application_id}&source_id=${activeRun.telemetry_source}`}>
            Mở dashboard đã lọc <ArrowRight size={13} />
          </Link>
        </section>
      )}

      {runError && (
        <div className="error-panel" role="alert">
          <AlertTriangle size={16} />
          <span>{runError}</span>
        </div>
      )}

      <section className="data-panel" aria-label="Danh mục kịch bản mô phỏng">
        <div className="toolbar">
          <div className="filters">
            {suites.length > 0 && (
              <>
                <span className="filter-label"><Layers size={14} /> Bộ mô phỏng</span>
                <select
                  className="select"
                  aria-label="Chọn bộ mô phỏng"
                  value={selectedSuiteId}
                  onChange={(e) => {
                    setSelectedSuiteId(e.target.value);
                    setSelectedApp('all');
                  }}
                >
                  {suites.map((suite) => (
                    <option key={suite.suite_id} value={suite.suite_id}>
                      {suite.name} ({suite.scenario_count})
                    </option>
                  ))}
                </select>
              </>
            )}
            <span className="filter-label"><Filter size={14} /> Ứng dụng</span>
            <select
              className="select"
              aria-label="Lọc theo ứng dụng"
              value={selectedApp}
              onChange={(e) => setSelectedApp(e.target.value)}
            >
              {appCategories.map((app) => (
                <option key={app} value={app}>
                  {app === 'all' ? 'Tất cả ứng dụng' : app}
                </option>
              ))}
            </select>
          </div>
          <button
            className="button button-icon"
            onClick={() => refetchScenarios()}
            aria-label="Làm mới danh mục"
          >
            <RotateCw size={15} />
          </button>
        </div>

        {isLoading && (
          <div className="state-panel">
            <RotateCw size={22} className="is-spinning" />
            <strong>Đang tải danh mục mô phỏng…</strong>
            <p>Đang nạp danh mục kịch bản và cấu hình benchmark.</p>
          </div>
        )}

        {fetchError && (
          <div className="error-panel" role="alert">
            <AlertTriangle size={18} />
            <span>Lỗi tải danh mục benchmark: {(fetchError as Error).message}</span>
          </div>
        )}

        {!isLoading && !fetchError && (
          <div className="scenario-layout">
            <div className="scenario-list" role="tablist" aria-label="Danh sách kịch bản">
              {filteredScenarios.length === 0 ? (
                <div className="state-panel">
                  <span>Không tìm thấy kịch bản phù hợp.</span>
                </div>
              ) : (
                filteredScenarios.map((scenario) => {
                  const isSelected = currentScenario?.scenario_id === scenario.scenario_id;
                  return (
                    <button
                      key={scenario.scenario_id}
                      role="tab"
                      aria-selected={isSelected}
                      className="scenario-item"
                      onClick={() => setSelectedScenarioId(scenario.scenario_id)}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <strong>{scenario.public_metadata.name}</strong>
                        <span
                          className="badge badge-square"
                          data-tone={scenario.execution_mode === 'fixture' ? 'info' : 'warning'}
                        >
                          {scenario.execution_mode === 'fixture' ? 'Offline fixture' : 'Real telemetry'}
                        </span>
                      </div>
                      <span>
                        {scenario.public_metadata.problem_id} · {scenario.public_metadata.fault_type}
                      </span>
                    </button>
                  );
                })
              )}
            </div>

            <div className="scenario-detail">
              {currentScenario ? (
                <>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
                    <div>
                      <p className="eyebrow">
                        {currentScenario.public_metadata.application} / {currentScenario.public_metadata.phase}
                      </p>
                      <h3>{currentScenario.public_metadata.name}</h3>
                    </div>
                    <span
                      className="badge badge-square"
                      data-tone={
                        currentScenario.public_metadata.severity === 'critical'
                          ? 'danger'
                          : currentScenario.public_metadata.severity === 'warning'
                          ? 'warning'
                          : 'info'
                      }
                    >
                      {currentScenario.public_metadata.severity.toUpperCase()}
                    </span>
                  </div>

                  <p>{currentScenario.public_metadata.description}</p>

                  <div className="scenario-facts">
                    <div className="fact">
                      <b>Dịch vụ</b>
                      <span className="mono">{currentScenario.public_metadata.service}</span>
                    </div>
                    <div className="fact">
                      <b>Fault Type</b>
                      <span className="mono">{currentScenario.public_metadata.fault_type}</span>
                    </div>
                    <div className="fact">
                      <b>Chế độ thực thi</b>
                      <span className="mono">{currentScenario.execution_mode}</span>
                    </div>
                    <div className="fact">
                      <b>Signal Family</b>
                      <span className="mono">{currentScenario.signal_family}</span>
                    </div>
                    <div className="fact">
                      <b>Log Profile</b>
                      <span className="mono">{currentScenario.log_type ?? 'None'}</span>
                    </div>
                    <div className="fact">
                      <b>Problem ID</b>
                      <span className="mono">{currentScenario.public_metadata.problem_id}</span>
                    </div>
                  </div>

                  <div style={{ marginTop: '20px', paddingTop: '16px', borderTop: '1px solid var(--line)' }}>
                    <label
                      htmlFor="lab-env-input"
                      style={{ display: 'block', fontSize: '11px', color: 'var(--subtle)', marginBottom: '6px' }}
                    >
                      Môi trường thực thi:
                    </label>
                    <div style={{ display: 'flex', gap: '10px', alignItems: 'center' }}>
                      <input
                        id="lab-env-input"
                        aria-label="Môi trường thực thi"
                        className="select"
                        style={{ maxWidth: '240px', padding: '6px 10px' }}
                        value={environmentInput}
                        onChange={(e) => setEnvironmentInput(e.target.value)}
                        placeholder="e.g. staging"
                      />
                      <button
                        className="button button-primary"
                        onClick={handleStartRun}
                        disabled={isSubmitting}
                      >
                        {isSubmitting ? (
                          <RotateCw size={15} className="is-spinning" />
                        ) : (
                          <Play size={15} />
                        )}
                        <span>{isSubmitting ? 'Đang kích hoạt…' : 'Kích hoạt benchmark'}</span>
                      </button>
                    </div>
                    <div style={{ marginTop: '8px', fontSize: '11px', color: 'var(--subtle)' }}>
                      💡 <em>Khi kích hoạt, hệ thống sẽ tự động phát luồng logs thật sự vào Loki (<code>/loki/api/v1/push</code>) để AI Agent và RCA Worker thu thập chứng cứ bằng LogQL thực tế.</em>
                    </div>
                  </div>
                </>
              ) : (
                <div className="state-panel">
                  <Activity size={24} />
                  <span>Chọn một kịch bản từ danh mục để xem chi tiết và kích hoạt.</span>
                </div>
              )}
            </div>
          </div>
        )}
      </section>

    </div>
  );
};
