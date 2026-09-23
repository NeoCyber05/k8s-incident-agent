# Hướng Dẫn Vận Hành Application Fleet Always-On Và Scenario Sessions Cho AIOps-ITS

Tài liệu này hướng dẫn các kỹ sư vận hành (SRE/DevOps) về kiến trúc, cổng kết nối, vòng đời phiên kịch bản, số đo giám sát Prometheus và các quy trình khôi phục sự cố cho hai ứng dụng mục tiêu (`hotel-reservation`, `social-network`) tích hợp giữa AIOpsLab và nền tảng AIOps-ITS.

---

## 1. Tổng Quan Kiến Trúc Always-On Fleet

Cả hai ứng dụng mục tiêu được triển khai và duy trì ở trạng thái luôn sẵn sàng (always-on) trên Kind cluster `kind-kind`:
- **Hotel Reservation**: Hệ thống đặt phòng khách sạn microservices chạy trong namespace `test-hotel-reservation`.
- **Social Network**: Mạng xã hội microservices dựa trên Thrift RPC chạy trong namespace `test-social-network`.
- **Observation Plane**: Hệ thống quan sát tập trung chạy trong namespace `observe` (Prometheus, Loki, Alertmanager, Grafana Alloy).
- **AIOpsLab Runtime**: Tiến trình controller điều phối vòng đời fleet, quản lý Kubernetes Lease và bồi hoàn lỗi tự động tại port `1818`.

---

## 2. Bảng Phân Bổ Cổng Mạng (NodePort & Local Gateway)

| Dịch Vụ | Namespace / Vị Trí | Cổng Container | Cổng NodePort / Local | Mục Đích |
|---|---|---|---|---|
| **Prometheus In-cluster** | `observe` | 9090 | `32000` | Thu thập metrics mục tiêu và đánh giá alert rules |
| **Alertmanager In-cluster** | `observe` | 9093 | `32001` | Quản lý cảnh báo và gửi webhook về AIOps-ITS API |
| **Loki In-cluster** | `observe` | 3100 | `32002` | Lưu trữ và truy vấn log của toàn bộ pod mục tiêu |
| **Hotel Reservation Frontend** | `test-hotel-reservation` | 5000 | `32010` | Cổng HTTP truy cập giao diện và API tìm kiếm khách sạn |
| **Social Network Frontend** | `test-social-network` | 8080 | `32011` | Cổng HTTP truy cập giao diện mạng xã hội qua Nginx |
| **AIOpsLab Runtime** | Docker Compose / Local | 1818 | `1818` | API quản trị fleet, reconcile và điều phối phiên kịch bản |
| **AIOps-ITS API** | Docker Compose / Local | 8000 | `8000` | Backend trung tâm tiếp nhận webhook, chat API, RCA engine |
| **AIOps Web Console** | Docker Compose / Local | 3000 | `3000` | Giao diện người dùng Web chọn target và giám sát sự cố |

---

## 3. Vòng Đời Phiên Kịch Bản (Scenario Session Lifecycle)

Mỗi kịch bản sự cố được thực thi dưới dạng một **Durable Scenario Session** có biên nhận đột biến (mutation receipt) lưu trong Kubernetes ConfigMap và được bảo vệ bởi Kubernetes Lease:

```text
[CREATED] 
    │
    ▼
[WAITING_FOR_TARGET] ──► [ACQUIRING_LEASE] ──► [VERIFYING_BASELINE]
                                                       │
                                                       ▼
                                         [STARTING_EXPERIMENT_WORKLOAD]
                                                       │
                                                       ▼
                                              [INJECTING_FAULT]
                                                       │
                                                       ▼
                                               [FAULT_ACTIVE]
                                                       │
                                                       ▼
                                                 [OBSERVING]
                                                       │
                                                       ▼
                                              [ALERT_DETECTED]
                                                       │
                                                       ▼
                                                [RCA_RUNNING]
                                                       │
                                                       ▼
                                                [RECOVERING]
                                                       │
                                                       ▼
                                            [VERIFYING_RECOVERY]
                                                       │
                                                       ▼
                                                 [COMPLETED]
```

### Nguyên Tắc Bồi Hoàn Bất Biến (Safety Invariants)
1. **Không Redeploy Ứng Dụng**: Quá trình bồi hoàn chỉ sửa đúng tài nguyên bị đột biến (rollback biến môi trường hoặc sửa targetPort). Tuyệt đối không xóa pod hoặc redeploy helm chart.
2. **Bảo Toàn Release Identity**: Giá trị `release_identity` sau khi hoàn thành phiên kịch bản phải hoàn toàn khớp với giá trị ban đầu:
   ```python
   assert release_identity_after == release_identity_before
   ```
3. **Giải Phóng Quyền Thuê (Lease Release)**: Mọi phiên kịch bản khi kết thúc (dù thành công hay thất bại) bắt buộc phải giải phóng Kubernetes Lease.

---

## 4. Danh Mục Số Đo Vận Hành Prometheus (Operational Metrics)

Endpoint `/metrics` của container `aiopslab-runtime:1818` xuất bản các metric tiêu chuẩn sau (được scrape định kỳ bởi Prometheus):

| Tên Metric | Kiểu (Type) | Nhãn (Labels) | Mô Tả |
|---|---|---|---|
| `aiopslab_fleet_target_state` | Gauge | `target`, `state` | Trạng thái hiện tại của ứng dụng mục tiêu (1 cho state active, 0 cho các state khác: `UNKNOWN`, `PROVISIONING`, `READY`, `DEGRADED`, `RECONCILING`, `FAILED`). |
| `aiopslab_reconcile_total` | Counter | `target`, `outcome` | Tổng số lần reconcile target theo kết quả (`success`, `drift_repaired`, `failed`, `skipped_leased`). |
| `aiopslab_session_active` | Gauge | `target` | Số phiên kịch bản đang hoạt động trên target (TUYỆT ĐỐI KHÔNG gắn label `run_id`). |
| `aiopslab_recovery_total` | Counter | `target`, `outcome` | Tổng số lần thực hiện phục hồi (`succeeded`, `failed`). |
| `aiopslab_telemetry_age_seconds` | Gauge | `target`, `source` | Độ trễ (tuổi) của dữ liệu telemetry mới nhất theo nguồn (`prometheus`, `loki`). |

---

## 5. Bảng Tra Cứu Runbooks Khắc Phục Sự Cố

Khi hệ thống gặp sự cố trong quá trình vận hành kịch bản hoặc chạy nền, người vận hành cần tham chiếu các SRE Runbook sau:

| Mã Runbook | Sự Cố & Dịch Vụ | Tài Liệu Hướng Dẫn |
|---|---|---|
| `rb-aiopslab-hotel-recovery-01` | Sai cấu hình MongoDB Geo service trong Hotel Reservation (HTTP 500 spike, Geo timeout) | `docs/runbooks/rb_aiopslab_hotel_recovery.md` |
| `rb-aiopslab-social-recovery-01` | Sai lệch `targetPort` (9090 -> 9999) của User Service trong Social Network (Thrift connection refused) | `docs/runbooks/rb_aiopslab_social_recovery.md` |
| `rb-aiopslab-orphaned-session-01` | Phiên kịch bản bị mồ côi do worker/runtime crash, kẹt Kubernetes Lease, target stuck `DEGRADED` | `docs/runbooks/rb_aiopslab_orphaned_session.md` |

---

## 6. Lệnh Vận Hành Và Kiểm Tra Định Kỳ

### 1. Kiểm tra Sức Khỏe Toàn Diện Fleet
```powershell
powershell -ExecutionPolicy Bypass -File scripts/verify-aiopslab-fleet.ps1
```
Thêm tham số kiểm tra ngâm tải 10 phút:
```powershell
powershell -ExecutionPolicy Bypass -File scripts/verify-aiopslab-fleet.ps1 -SoakMinutes 10
```

### 2. Thực Thi Nghiệm Thu Kịch Bản Chấp Nhận (Acceptance)
```powershell
# Hotel Reservation
powershell -ExecutionPolicy Bypass -File scripts/accept-aiopslab.ps1 -Application hotel-reservation -Scenario misconfig_app_hotel_res

# Social Network
powershell -ExecutionPolicy Bypass -File scripts/accept-aiopslab.ps1 -Application social-network -Scenario k8s_target_port_misconfig
```

### 3. Diễn Tập Phục Hồi Gián Đoạn Container & Expired Lease
```powershell
powershell -ExecutionPolicy Bypass -File scripts/test-aiopslab-runtime-recovery.ps1
```

---

## 7. Phối Hợp Đa Kênh Và Quản Trị Chat Sessions (Web Console & Telegram)

Hệ thống Chat Sessions bền vững hợp nhất trao đổi giữa Web Console (`/assistant`, `/alerts/{id}`) và Telegram bot:

### 1. Phân Loại Phiên Hội Thoại
- **Incident Sessions (`INCIDENT`)**: Tự động tạo cùng `IncidentCase` khi có cảnh báo firing đầu tiên trên target. Toàn bộ tin nhắn trao đổi trên Web và Telegram liên quan đến sự cố được gom chung vào một dòng thời gian duy nhất với số thứ tự sequence tăng dần đều.
- **Ad-hoc Sessions (`ADHOC`)**: Tạo thủ công bởi kỹ sư vận hành để khảo sát (`SYSTEM` scope) hoặc điều tra chuyên sâu một ứng dụng mục tiêu (`TARGET` scope).

### 2. Vòng Đời Tự Động Hóa (Maintenance Worker)
- **Tự động đóng sự cố (Auto-close)**: Khi toàn bộ cảnh báo gắn với sự cố đã chuyển sang `RESOLVED`, hệ thống chuyển trạng thái sang `RECOVERY_PENDING` và đặt thời gian chờ 600 giây (`INCIDENT_CLOSE_GRACE_SECONDS`). Sau khi hết thời gian này mà không có cảnh báo mới bắn lại, `ChatSessionMaintenanceWorker` sẽ tự động đóng cả Incident và Session sang `CLOSED`.
- **Tự động lưu trữ (Auto-archive)**: Phiên ad-hoc không có tin nhắn mới trong 24 giờ (`CHAT_SESSION_ARCHIVE_HOURS`) sẽ được chuyển sang `ARCHIVED`. Phiên sẽ tự động quay lại `ACTIVE` ngay khi có tin nhắn mới từ người dùng.
- **Đặt tên tự động (Auto-naming)**: Sau lượt hỏi-đáp đầu tiên của phiên ad-hoc, worker sẽ gọi LLM tạo tiêu đề tiếng Việt súc tích (dưới 80 ký tự). Sau 3 lần thử thất bại, hệ thống tự động áp dụng tiêu đề fallback từ tin nhắn của người dùng.

### 3. Quy Tắc Phản Hồi Telegram
- Nhấn nút **"Thảo luận & Xử lý"** (`discuss:<session_id>`) trên thông báo sự cố Telegram để kích hoạt Force-Reply prompt.
- Mọi phản hồi Reply-To tới tin nhắn cảnh báo hoặc tin nhắn trợ lý đều được dẫn về đúng phiên sự cố.
- Khi phiên đã `CLOSED`, nỗ lực reply qua Telegram sẽ nhận được thông báo phiên đã kết thúc và đường dẫn xem lại biên bản tại Web Console (`/assistant/{session_id}`).
