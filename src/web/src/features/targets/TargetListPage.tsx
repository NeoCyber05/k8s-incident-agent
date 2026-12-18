import { useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { AlertOctagon, AlertTriangle, HelpCircle, RefreshCw, ShieldCheck } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { KpiTile } from '../../components/KpiTile';
import { SegmentedControl } from '../../components/SegmentedControl';
import { fetchSloOverview } from '../slo/api';
import { SloCard } from '../slo/SloCard';
import type { SloState } from '../slo/types';
import { InfraTab } from './InfraTab';
import './targets.css';

type TabKey = 'slo' | 'infra';

export function TargetListPage() {
  const [params, setParams] = useSearchParams();
  const tab: TabKey = params.get('tab') === 'infra' ? 'infra' : 'slo';
  const changeTab = (value: TabKey) => {
    setParams(previous => {
      const next = new URLSearchParams(previous);
      if (value === 'infra') next.set('tab', value);
      else next.delete('tab');
      return next;
    }, { replace: true });
  };
  return (
    <div className="targets-page">
      <PageHeader
        className="targets-page-header"
        eyebrow="K8s Incident Agent · Độ tin cậy"
        title="Mục tiêu vận hành"
        description={tab === 'slo'
          ? 'SLO theo ứng dụng: mức đạt, ngân sách lỗi còn lại và tốc độ tiêu hao.'
          : 'Workloads, endpoints và telemetry theo mục tiêu vận hành.'}
        actions={<SegmentedControl<TabKey> label="Nội dung" value={tab} onChange={changeTab}
          options={[{ value: 'slo', label: 'SLO' }, { value: 'infra', label: 'Hạ tầng' }]} />}
      />
      {tab === 'slo' ? <SloTab /> : <InfraTab />}
    </div>
  );
}

function SloTab() {
  const query = useQuery({
    queryKey: ['slo-overview'],
    queryFn: ({ signal }) => fetchSloOverview({ signal }),
    refetchInterval: 30000,
  });
  const retry = <button type="button" className="targets-retry" onClick={() => void query.refetch()}
    disabled={query.isFetching}>Thử lại</button>;
  if (query.isError && !query.data) {
    return <StatePanel state="error" title="Không tải được SLO" description={query.error.message} action={retry} />;
  }
  const items = query.data?.items ?? [];
  const count = (state: SloState) => items.filter(item => item.state === state).length;
  const value = (state: SloState) => query.data ? count(state) : undefined;
  const loading = query.isPending;
  return (
    <>
      {query.isError && query.data && <StatePanel state="error" title="SLO chưa được cập nhật"
        description="Đang hiển thị dữ liệu lần đánh giá trước." action={retry} />}
      <div className="slo-kpi-grid">
        <KpiTile label="Đạt mục tiêu" icon={ShieldCheck} tone="ok" loading={loading} value={value('met')} />
        <KpiTile label="Nguy cơ" icon={AlertTriangle} tone={count('at_risk') ? 'warn' : undefined}
          loading={loading} value={value('at_risk')} foot="Burn ≥ 2× hoặc ngân sách < 25%" />
        <KpiTile label="Vi phạm" icon={AlertOctagon} tone={count('breached') ? 'critical' : undefined}
          loading={loading} value={value('breached')} foot="Dưới mục tiêu trong cửa sổ" />
        <KpiTile label="Chưa có dữ liệu" icon={HelpCircle} loading={loading} value={value('no_data')}
          foot="Thiếu tín hiệu Prometheus" />
      </div>
      {query.data && <p className="slo-updated"><RefreshCw size={12} aria-hidden />
        Đánh giá lúc {new Date(query.data.evaluated_at).toLocaleTimeString('vi-VN')} · tự làm mới 30s
      </p>}
      {loading ? <StatePanel state="loading" title="Đang đánh giá SLO..." /> : items.length ? (
        <div className="slo-grid">{items.map(item => <SloCard key={item.application_id} slo={item} />)}</div>
      ) : <StatePanel state="empty" title="Chưa có ứng dụng nào được đăng ký" />}
    </>
  );
}
