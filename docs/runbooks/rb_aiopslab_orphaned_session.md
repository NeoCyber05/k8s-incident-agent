---
id: rb-aiopslab-orphaned-session-01
title: "Khắc Phục Sự Cố Phiên Kịch Bản Mồ Côi (Orphaned Scenario Session) Và Kẹt Kubernetes Lease"
service: "aiopslab-runtime"
symptoms:
  - "SessionLeaseConflict"
  - "TargetStuckInFaultActive"
  - "TargetStuckInDegraded"
  - "ExperimentWorkerCrashOrInterrupted"
tags: ["aiopslab-runtime", "lease", "concurrency", "recovery", "orphan", "sre"]
severity: "high"
required_permissions: ["k8s:leases:get", "k8s:leases:delete", "k8s:configmaps:get", "aiopslab:experiments:get", "aiopslab:experiments:recover"]
verified_date: "2026-09-14"
author: "team-sre@aiops-its.local"
---

# Tóm Tắt Sự Cố
Sự cố xảy ra khi tiến trình Worker hoặc Runtime bị sập (crash) hoặc mất kết nối mạng đột ngột trong khi phiên kịch bản đang ở trạng thái `FAULT_ACTIVE` hoặc `INJECTING_FAULT`.
Hậu quả:
- Khóa độc quyền Kubernetes Lease (`aiops-its-lease` hoặc `aiops-its-experiment-lock`) không được giải phóng kịp thời.
- Các kịch bản mới bị từ chối với lỗi HTTP 409 `SESSION_LEASE_CONFLICT`.
- Target application có thể bị kẹt ở trạng thái lỗi `DEGRADED` do mutation chưa được bồi hoàn.

## Các Bước Chẩn Đoán Ban Đầu (5 Phút Đầu)
1. **Kiểm tra Trạng thái Lease trong Kubernetes**:
   ```powershell
   kubectl get lease -A | Select-String "aiops-its"
   ```
   - Xác định `holderIdentity` và thời gian `renewTime` của Lease.
2. **Kiểm tra Biên nhận Đột biến (Mutation Receipts)**:
   ```powershell
   kubectl get configmap -A -l "aiops-its.session/id" --show-labels
   ```
   - Kiểm tra xem có ConfigMap biên nhận nào mang nhãn `phase=FAULT_ACTIVE` hoặc `mutation_attempted=true` hay không.
3. **Kiểm tra Runtime Experiments API**:
   ```powershell
   Invoke-RestMethod -Uri "http://localhost:1818/runtime/applications" -Method Get
   ```
   - Xác định target nào đang ở trạng thái `DEGRADED` hoặc `RECONCILING`.

## Quy Trình Khắc Phục (Remediation)
1. **Kích hoạt Cơ Chế Tự Phục Hồi Của Runtime (Reconcile Orphans)**:
   - Khi Lease hết hạn (TTL mặc định 60 giây), AIOpsLab Runtime sẽ tự động phát hiện qua vòng lặp `reconcile_orphans()`.
   - Nếu muốn kích hoạt thủ công ngay lập tức qua API:
     ```powershell
     Invoke-RestMethod -Uri "http://localhost:1818/runtime/experiments/<orphaned_run_id>/recover" -Method Post
     ```
   - Đảm bảo trả về `recovery_status == "SUCCEEDED"`.
2. **Giải Phóng Khẩn Cấp Lease Bị Treo (Emergency Manual Break)**:
   - Nếu tiến trình giữ quyền đã chết hoàn toàn và Lease đã quá hạn nhưng chưa được giải phóng:
     ```powershell
     kubectl delete lease aiops-its-experiment-lock -n <target-namespace>
     ```
   - **CẢNH BÁO**: Chỉ xóa Lease khi đã xác nhận tiến trình worker cũ không còn chạy (tránh split-brain).
3. **Kích hoạt Reconcile Ứng Dụng Đưa Về READY**:
   ```powershell
   Invoke-RestMethod -Uri "http://localhost:1818/runtime/applications/<target_id>/reconcile" -Method Post
   ```
4. **Xác Minh Sau Khắc Phục**:
   - Kiểm tra `GET /runtime/applications/<target_id>` trả về `state: "READY"`.
   - Kiểm tra không còn Lease active.
   - Kiểm tra `release_identity` khớp với ban đầu.
