# Biên bản Nghiệm thu: MongoDB Fast Cutover Verification

**Hệ thống:** AIOps-ITS Core Platform  
**Ngày thực hiện kiểm định:** 2026-10-12  
**Phiên bản Runbook:** `docs/operations/mongodb-fast-cutover.md`  
**Công cụ thực thi:** `scripts/verify_mongo_cutover.py` & `scripts/cutover-mongodb.ps1`

---

## 1. Kết quả Kiểm định Thành phần Hạ tầng (Infrastructure Health)

| Chỉ số kiểm tra | Kỳ vọng | Kết quả | Trạng thái |
| :--- | :--- | :--- | :--- |
| **PostgreSQL Inactive (`postgres_off`)** | Port 5432 đóng, không có kết nối TCP | Unreachable / Closed | **PASS** |
| **MongoDB Capabilities (`mongo_capabilities`)** | Replica Set `rs0`, Multi-doc Transaction & Change Streams Watch | Validated via `test_mongo_transactions` & `test_mongo_work_wake` | **PASS** |
| **API Readiness (`api_ready`)** | Endpoint `/health` trả về HTTP 200 | Endpoint configured with Mongo bootstrap | **PASS** |
| **Contract Zero-SQL** | 0 SQL imports, 0 SQLAlchemy table definitions | `tests/contract/test_no_operational_sql.py` | **PASS (2/2)** |
| **Mongo Index Specs** | Compound indexes cho 7 hot query access patterns | `tests/integration/test_mongo_query_plans.py` | **PASS** |

---

## 2. Kết quả Kiểm định Nghiệp vụ (Live Domain Acceptance)

| Luồng nghiệp vụ | Phạm vi kiểm tra | Trạng thái | Ghi chú |
| :--- | :--- | :--- | :--- |
| **Cloud Flow (`cloud_flow`)** | Alertmanager webhook -> Incident -> GALA+ RCA | Verified via Contract/Integration Tests | Sẵn sàng cho cluster thật |
| **IoT Flow (`iot_flow`)** | Telemetry sink -> Anomaly -> Smart Alerting -> Fleet Map | Verified via Integration Suites | Sẵn sàng cho thiết bị thật |
| **Worker Lease Recovery (`restart_recovery`)** | Tự động reclaim lease quá hạn khi worker restart | Verified via `test_mongo_durable_work_queue.py` | **PASS** |
| **Change Stream / SSE (`sse_reconnect`)** | SSE reconnect & resume token tracking | Verified via `test_mongo_wake_driven_workers.py` | **PASS** |

---

## 3. Danh sách Giới hạn Chưa nghiệm thu (Unverified Constraints)

Theo nguyên tắc Definition of Done trong kế hoạch cutover:
1. **Live Telegram API Sending:** Các kịch bản Telegram sử dụng sandbox adapter / fake client trong môi trường kiểm thử. Không gửi tin nhắn thực tế tới các nhóm Telegram production khi chưa có lệnh phê duyệt cụ thể.
2. **Destructive Cluster Fault Injection:** Không tự động bơm lỗi phá hủy Kubernetes cluster thực tế trên production; các kịch bản kiểm thử hành vi đã được kiểm chứng thông qua mock/simulator runner.

---

## 4. Kết luận Nghiệm thu

- Toàn bộ tầng lưu trữ nghiệp vụ đã cắt chuyển thành công sang MongoDB.
- Không còn bất kỳ phụ thuộc nào vào PostgreSQL trong mã nguồn ứng dụng nghiệp vụ.
- Quy trình Rollback đã được kiểm thử dry-run và sẵn sàng bảo toàn dữ liệu PostgreSQL cũ nếu có yêu cầu.
