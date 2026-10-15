# GALA+ Graph-Augmented RCA Operations Runbook

Tempo tracing operations: [tempo-cutover.md](tempo-cutover.md). Tempo is the only
trace backend; application SDK wire receivers are hosted by Alloy.

Tài liệu hướng dẫn vận hành, cấu hình, kiểm thử chấp nhận (live acceptance) và quy trình chuyển đổi / khôi phục (rollout & rollback) cho engine phân tích nguyên nhân gốc GALA+ (`gala_plus`) trong hệ thống AIOps-ITS.

---

## 1. Tổng quan kiến trúc & Ma trận cấu hình

AIOps-ITS hỗ trợ nhiều chế độ chạy RCA thông qua cấu hình biến môi trường với ma trận ưu tiên sau:

| `RCA_ENGINE` | `RCA_USE_LANGGRAPH` | Engine thực thi | Mô tả hành vi |
|---|---|---|---|
| `legacy` | `false` (default) | Direct LLM RCA Loop | Chế độ mặc định gốc: LLM xử lý trực tiếp bundle chứng cứ |
| `legacy` | `true` | Legacy LangGraph | Đồ thị trạng thái LangGraph cổ điển với các tool độc lập |
| `gala_plus` | `false` | GALA+ RCA Engine | Đồ thị GALA+ đa nguồn (Metrics, Traces, Logs, Topology) |
| `gala_plus` | `true` | GALA+ RCA Engine | GALA+ có độ ưu tiên cao hơn cờ `RCA_USE_LANGGRAPH` |

### Ma trận biến môi trường cơ sở (.env)

```dotenv
# Cấu hình RCA Engine
RCA_ENGINE=legacy
RCA_USE_LANGGRAPH=false

# Cấu hình Shadow Mode (chạy ngầm GALA+ để so sánh mà không ghi đè kết quả legacy)
GALA_SHADOW_ENABLED=false
GALA_SHADOW_TARGET_IDS=

# Cổng truy cập Telemetry & Tempo cho Hotel Reservation & Social Network
# In-cluster Tempo Hotrod / Traces:
# Hotel Reservation: http://localhost:3200/ready
# Social Network:    http://localhost:3200/ready
```

---

## 2. Các giới hạn an toàn vận hành (Hard Budgets)

GALA+ áp dụng các giới hạn an toàn nghiêm ngặt nhằm tránh cạn kiệt tài nguyên:
- **Thời gian chạy tối đa toàn bộ (whole run timeout)**: **240** giây (dưới ngưỡng lease 300s của RCA worker).
- **Thời gian nhánh tối đa (per-branch timeout)**: 120 giây.
- **Ngân sách Token tối đa (aggregate LLM token budget)**: **80000** tokens (tổng prompt + completion).
- **Số nút điều tra tối đa**: 12 dịch vụ trong topology.
- **Số nhánh điều tra đồng thời (concurrency cap)**: tối đa 3 luồng.
- **Cơ chế suy thoái an toàn (Safe Fallback)**: Khi LLM thất bại hoặc vi phạm citation, hệ thống tự động suy diễn Root Cause từ bảng xếp hạng Top-3 xác định dựa trên chứng cứ cục bộ mà không để RCA rơi vào trạng thái lỗi rỗng.

---

## 3. Các loại chứng cứ phái sinh (Derived Evidence)

GALA+ lưu trữ các chứng cứ có cấu trúc sau vào cơ sở dữ liệu chứng cứ:
1. `GRAPH` (`gala.graph.v1`): Tô-pô phụ thuộc động suy ra từ Traces Tempo và Istio runtime metrics.
2. `LOCALIZATION` (`gala.localization.v1`): Kết quả hợp nhất đa phương thức (FC-ADL, BARO, STRIX) với điểm tin cậy đã chuẩn hóa.
3. `DIAGNOSTIC` (`gala.diagnostic.v1`): Gói dữ liệu chẩn đoán giới hạn cho dịch vụ mục tiêu (logs lỗi, trace spans chậm nhất, 1-hop dependencies).

---

## 4. Shadow Mode & Quy trình so sánh (Rollout Strategy)

Để kiểm chứng GALA+ trên môi trường sản xuất hoặc staging mà không gây rủi ro:
1. Giữ nguyên `RCA_ENGINE=legacy` làm thẩm quyền chính.
2. Bật `GALA_SHADOW_ENABLED=true` và liệt kê các target thử nghiệm trong `GALA_SHADOW_TARGET_IDS` (ví dụ `hotel-reservation`).
3. GALA+ sẽ chạy song song ngầm trên bản sao của evidence bundle, ghi nhận metrics và lưu trữ chứng cứ phái sinh để so sánh, nhưng báo cáo chính thức gửi đến Telegram / On-call vẫn từ `legacy`.
4. Không có rủi ro: nếu shadow run gặp sự cố, lỗi được nuốt lại và không ảnh hưởng đến trạng thái RCA của legacy.

---

## 5. Quy trình Chuyển đổi chính thức (Promote to gala_plus)

Khi các chỉ số shadow mode đạt yêu cầu:
1. Thiết lập biến môi trường:
   ```dotenv
   RCA_ENGINE=gala_plus
   ```
2. Khởi động lại worker:
   ```bash
   docker compose -f infra/local/compose.yaml restart aiops-its-rca-worker
   ```
3. Theo dõi bảng điều khiển Prometheus:
   - `aiops_gala_phase_duration_seconds`
   - `aiops_gala_run_duration_seconds`
   - `aiops_gala_investigated_nodes`
   - `aiops_gala_rwr_mass_error`

---

## 6. Quy trình Khôi phục Khẩn cấp (Immediate Rollback)

Nếu phát hiện bất thường, người vận hành có thể khôi phục ngay lập tức về legacy mà không cần migrate cơ sở dữ liệu:
```dotenv
RCA_ENGINE=legacy
RCA_USE_LANGGRAPH=false
GALA_SHADOW_ENABLED=false
```
Khởi động lại worker:
```bash
docker compose -f infra/local/compose.yaml restart aiops-its-rca-worker
```

---

## 7. Kịch bản kiểm thử chấp nhận trực tiếp (Live Acceptance)

Để nghiệm thu hệ thống với cụm dịch vụ thực tế (AIOpsLab cluster):
```powershell
powershell -ExecutionPolicy Bypass -File scripts/accept-gala-plus.ps1 `
  -Application hotel-reservation `
  -ScenarioId misconfig_app_hotel_res-detection-1 `
  -OutputDirectory trace_output/gala-plus/hotel
```

Kịch bản sẽ tự động xác minh:
1. Tempo readiness at `http://localhost:3200/ready` and fresh, namespace-scoped application traces.
2. Vòng đời: `stable baseline` -> `fault injection` -> `real telemetry` -> `Alertmanager firing` -> `GALA+ Top-3 & investigation` -> `grounded report` -> `recovery` -> `alert resolved`.
3. Tuân thủ giới hạn **240** giây và **80000** tokens.

> [!WARNING]
> Việc chưa chạy kịch bản live acceptance trên môi trường thật không cấu thành bằng chứng nghiệm thu (Unrun live acceptance is not proof of production readiness). Chỉ các phiên chạy thực tế thu thập đầy đủ telemetry mới được coi là hoàn tất nghiệm thu.
