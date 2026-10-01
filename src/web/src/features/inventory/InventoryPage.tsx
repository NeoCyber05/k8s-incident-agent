import React, { useState } from 'react';
import { KeyRound } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { getInventoryToken, InventoryApiError, setInventoryToken } from './api';
import { DevicesTab } from './DevicesTab';
import { DeviceTypesTab } from './DeviceTypesTab';
import { ImportExportPanel } from './ImportExportPanel';
import { InfrastructureTab } from './InfrastructureTab';
import { useInventory } from './useInventory';
import './inventory.css';

type Tab = 'devices' | 'infrastructure' | 'types';
const TABS: { id: Tab; label: string }[] = [
  { id: 'devices', label: 'Thiết bị' },
  { id: 'infrastructure', label: 'Hạ tầng' },
  { id: 'types', label: 'Loại thiết bị' },
];

export const InventoryPage: React.FC = () => {
  const [tab, setTab] = useState<Tab>('devices');
  const [tokenDraft, setTokenDraft] = useState(getInventoryToken());
  const [token, setToken] = useState(getInventoryToken());
  const { data, error, isLoading } = useInventory();
  const canEdit = token.length > 0;

  const saveToken = () => {
    setInventoryToken(tokenDraft);
    setToken(getInventoryToken());
  };

  return (
    <div className="inventory-page">
      <PageHeader
        eyebrow="AIOps-ITS · Inventory"
        title="Thiết bị ITS"
        description="Quản lý nút giao, tủ, switch, uplink, thiết bị và catalog loại thiết bị. Thay đổi có hiệu lực trên bản đồ, cảnh báo và agent trong vài giây."
        actions={
          <div className="inventory-token">
            <KeyRound size={14} aria-hidden="true" />
            <label htmlFor="inventory-token">Admin token</label>
            <input
              id="inventory-token"
              type="password"
              value={tokenDraft}
              placeholder="Chỉ xem nếu để trống"
              onChange={(event) => setTokenDraft(event.target.value)}
            />
            <button type="button" onClick={saveToken}>Lưu token</button>
          </div>
        }
      />

      <div className="inventory-toolbar">
        <div role="tablist" aria-label="Nhóm dữ liệu" className="inventory-tabs">
          {TABS.map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={tab === item.id}
              className="inventory-tab"
              onClick={() => setTab(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
        <ImportExportPanel canEdit={canEdit} />
      </div>

      {isLoading ? (
        <StatePanel state="loading" title="Đang tải inventory…" />
      ) : error ? (
        error instanceof InventoryApiError && error.status === 404 ? (
          <StatePanel state="empty" title="Module ITS chưa bật" description="Đặt ITS_MODULE_ENABLED=true cho API rồi tải lại trang." />
        ) : (
          <StatePanel state="error" title="Không tải được inventory" description={(error as Error).message} />
        )
      ) : data ? (
        tab === 'devices' ? (
          <DevicesTab data={data} canEdit={canEdit} />
        ) : tab === 'infrastructure' ? (
          <InfrastructureTab data={data} canEdit={canEdit} />
        ) : (
          <DeviceTypesTab data={data} canEdit={canEdit} />
        )
      ) : null}
    </div>
  );
};
