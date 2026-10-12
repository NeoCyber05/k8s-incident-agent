# Runbook: MongoDB Fast Cutover và Safe Rollback

Tài liệu hướng dẫn vận hành cutover chuyển đổi toàn diện tầng lưu trữ dữ liệu nghiệp vụ (Operational Persistence) của hệ thống **AIOps-ITS** từ PostgreSQL sang MongoDB, bao gồm cơ chế kiểm tra trước (Preflight), chạy thử lập kế hoạch (Plan mode), chuyển đổi thực tế (Cutover mode), hoàn nguyên an toàn (Rollback mode) và kiểm định nghiệm thu (Acceptance verification).

---

## 1. Mục tiêu và Phạm vi

- **Mục tiêu:** Chuyển đổi 100% dữ liệu hoạt động và trạng thái nghiệp vụ (Alerts, Incidents, Actions, RCA, Notifications, Chat Sessions, LLM Connections & Bindings, Lab Scenarios) sang MongoDB Replica Set (`rs0`).
- **Nguyên tắc không hồi quy:**
  - Không còn bất kỳ operational SQL import (`sqlalchemy`, `asyncpg`, `alembic`, `psycopg2`) nào trong `src/backend/aiops_its`.
  - Không fallback về PostgreSQL khi gặp lỗi.
  - PostgreSQL container được tắt hoàn toàn trong quá trình cutover (`postgres_off: true`).
  - Dữ liệu volume PostgreSQL cũ được bảo tồn nguyên vẹn để phục vụ rollback nếu cần, tuyệt đối không chạy `docker volume rm` hay `down -v`.

---

## 2. Công cụ Hỗ trợ Vận hành

Hệ thống cung cấp 2 công cụ chính nằm trong thư mục `scripts/`:

1. **`scripts/cutover-mongodb.ps1`**:
   - Điều phối toàn bộ vòng đời cutover trên môi trường triển khai.
   - Hỗ trợ 3 chế độ: `Plan` (mặc định, dry-run), `Cutover` (chuyển đổi có xác nhận), `Rollback` (hoàn nguyên an toàn).
2. **`scripts/verify_mongo_cutover.py`**:
   - Công cụ kiểm tra độc lập và đánh giá trạng thái cutover.
   - Hỗ trợ 2 chế độ: `--mode read-only` (kiểm tra trạng thái hạ tầng) và `--mode acceptance` (nghiệm thu live domain).
   - Tự động che giấu thông tin nhạy cảm (sanitizing credentials/passwords) trong JSON output.

---

## 3. Quy trình Thực hiện Cutover

### Bước 1: Dry-Run Lập kế hoạch (Plan Mode)

Trước khi thực hiện bất kỳ thay đổi nào trên môi trường, người vận hành phải chạy kiểm tra ở chế độ `Plan`:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/cutover-mongodb.ps1 -Mode Plan
```

**Mục đích:**
- In danh sách đầy đủ các bước thực hiện, dịch vụ Compose bị ảnh hưởng (`aiops-its-api`, `aiops-its-action-runner`, `aiops-its-action-worker`, `aiops-its-outbox-relay`, `aiops-its-telegram-chat-worker`).
- Xác nhận đường dẫn lưu checkpoint (`tmp/checkpoints/mongo-cutover`).
- Không thực hiện bất kỳ hành động dừng hay ghi đè container nào.

---

### Bước 2: Kiểm tra Tiền điều kiện (Preflight Checks)

Người vận hành cần đảm bảo:
1. Docker daemon đang hoạt động bình thường.
2. MongoDB container đang chạy với cờ Replica Set `--replSet rs0` và đã khởi tạo `rs.initiate()`.
3. Không có tiến trình Lab fault hoặc Action control plane nào đang ở trạng thái chưa hoàn tất (`in-flight` hoặc `un-reconciled`).

---

### Bước 3: Đóng băng Ingress và Dừng Writer Services

1. Ngắt lưu lượng tiếp nhận từ bên ngoài (API, Telegram webhook/polling):
   ```bash
   docker compose -f infra/local/compose.yaml stop aiops-its-api
   ```
2. Dừng toàn bộ các background worker để tránh tranh chấp ghi đồng thời:
   ```bash
   docker compose -f infra/local/compose.yaml stop \
     aiops-its-action-runner \
     aiops-its-action-worker \
     aiops-its-outbox-relay \
     aiops-its-telegram-chat-worker
   ```

---

### Bước 4: Khởi tạo Schema và Chỉ mục MongoDB (Bootstrap)

Chạy tiến trình bootstrap để tạo toàn bộ collections nghiệp vụ và compound index:

```powershell
uv run --project . python -m aiops_its.mongo_bootstrap
```

Quá trình này giữ nguyên dữ liệu hiện có trong MongoDB (telemetry, inventory, asset catalog), không xoá bỏ bất kỳ documents nào.

---

### Bước 5: Khởi động Hệ thống với MongoDB (PostgreSQL TẮT)

Khởi động lại API và các worker sử dụng cấu hình kết nối MongoDB. Dịch vụ `postgres` được giữ ở trạng thái dừng (`exited` / port 5432 closed):

```bash
docker compose -f infra/local/compose.yaml up -d \
  aiops-its-mongodb \
  aiops-its-api \
  aiops-its-action-runner \
  aiops-its-action-worker \
  aiops-its-telegram-chat-worker
```

---

### Bước 6: Kiểm tra Trạng thái sau Cutover (Verification)

Chạy script kiểm tra trạng thái ở chế độ `read-only`:

```powershell
uv run --project . python scripts/verify_mongo_cutover.py --mode read-only --output docs/operations/mongodb-fast-cutover-verification.json
```

**Yêu cầu kiểm tra tối thiểu:**
- `postgres_off`: `true` (Port 5432 không phản hồi kết nối).
- `mongo_capabilities`: `true` (Ping thành công, Replica Set hoạt động, hỗ trợ Transaction và Change Stream).
- `api_ready`: `true` (API `/health` phản hồi HTTP 200).

---

## 4. Kế hoạch Hoàn nguyên An toàn (Rollback Procedure)

Nếu việc cutover gặp sự cố không thể khắc phục hoặc không đạt tiêu chuẩn nghiệm thu, thực hiện rollback về PostgreSQL:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/cutover-mongodb.ps1 -Mode Rollback
```

**Các bước tự động của Rollback:**
1. Dừng ngay lập tức các API và worker đang kết nối tới MongoDB.
2. Khôi phục lại file cấu hình `compose.yaml` gốc từ thư mục checkpoint (`tmp/checkpoints/mongo-cutover/compose.backup.yaml`).
3. Khởi động lại dịch vụ `postgres` và các worker cũ với dữ liệu volume PostgreSQL nguyên vẹn.
4. Xác minh hệ thống PostgreSQL cũ sẵn sàng hoạt động trở lại.

> [!CAUTION]
> **Quy định dữ liệu khi Rollback:**
> Không đồng bộ ngược các bản ghi mới phát sinh trên MongoDB về PostgreSQL. Dữ liệu PostgreSQL trước thời điểm cutover được bảo toàn 100%.

---

## 5. Tiêu chí Nghiệm thu Live Acceptance (`--mode acceptance`)

Để đạt trạng thái nghiệm thu `acceptance_complete: true`, cả 7 tiêu chí sau bắt buộc phải đạt:

| Tiêu chí | Mô tả |
| :--- | :--- |
| `mongo_capabilities` | MongoDB Replica Set đáp ứng Transaction và Change Stream. |
| `postgres_off` | PostgreSQL đã tắt hoàn toàn, không có kết nối TCP. |
| `api_ready` | Backend API phản hồi HTTP 200 sẵn sàng phục vụ. |
| `cloud_flow` | Luồng Cloud Alertmanager webhook -> Incident -> RCA hoàn thành. |
| `iot_flow` | Luồng IoT telemetry anomaly -> Incident -> Smart Alert hoàn thành. |
| `restart_recovery` | Worker khởi động lại tự động thu hồi (reclaim) claim lease hết hạn. |
| `sse_reconnect` | Client SSE kết nối lại và khôi phục stream thông qua resume token. |

Khi chạy ở môi trường lab nội bộ không có kết nối cluster Kubernetes thật hoặc thiết bị phần cứng thật, các hạng mục đó được ghi nhận rõ ràng là `unverified` trong báo cáo nghiệm thu.
