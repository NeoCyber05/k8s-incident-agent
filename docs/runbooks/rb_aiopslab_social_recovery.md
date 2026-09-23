---
id: rb-aiopslab-social-recovery-01
title: "Khôi Phục Sự Cố Sai Lệch TargetPort Dịch Vụ Social Network (User Service)"
service: "social-network"
symptoms:
  - "AIOpsLabSocialTargetPortMismatch"
  - "ThriftConnectionRefused"
  - "NginxThrift500Spike"
  - "NoEndpointsAvailable"
tags: ["social-network", "user-service", "k8s-service", "target-port", "thrift", "aiopslab"]
severity: "critical"
required_permissions: ["k8s:services:get", "k8s:services:patch", "k8s:endpoints:get", "aiopslab:experiment:recover"]
verified_date: "2026-09-14"
author: "team-sre@aiops-its.local"
---

# Tóm Tắt Sự Cố
Sự cố xảy ra khi kịch bản `k8s_target_port_misconfig` sửa đổi `targetPort` của Kubernetes Service `user-service` từ cổng chuẩn `9090` sang cổng không tồn tại `9999` trong namespace `test-social-network`.
Hậu quả: Container pod `user-service` vẫn lắng nghe trên cổng 9090, nhưng traffic từ `nginx-thrift` gửi tới Service không thể forward tới endpoint của pod, gây lỗi kết nối Thrift và frontend trả về HTTP 500.

## Các Bước Chẩn Đoán Ban Đầu (5 Phút Đầu)
1. **Kiểm tra Cảnh báo Prometheus/Alertmanager**:
   - Alert firing: `AIOpsLabSocialTargetPortMismatch` với label `application="social-network"`.
2. **Kiểm tra Cấu hình targetPort của Service**:
   - Truy vấn Kubernetes Service:
     ```powershell
     kubectl get svc user-service -n test-social-network -o jsonpath='{.spec.ports[0].targetPort}'
     ```
   - Nếu kết quả trả về `9999` (khác với chuẩn `9090`), đây chính là nguyên nhân gây đứt gãy đường dẫn mạng.
3. **Kiểm tra Endpoints của Service**:
   ```powershell
   kubectl get endpoints user-service -n test-social-network
   ```
   - Xác nhận cổng endpoint đang trỏ vào 9999 thay vì 9090.
4. **Kiểm tra Log Nginx-Thrift**:
   - Truy vấn Loki qua endpoint `:32002`:
     ```logql
     {namespace="test-social-network", app="nginx-thrift"} |= "connect() failed" or |= "Broken pipe"
     ```

## Quy Trình Khắc Phục (Remediation)
1. **Khắc phục Tự động Qua AIOpsLab Runtime API (Khuyến nghị)**:
   - Gửi yêu cầu bồi hoàn tới runtime service:
     ```powershell
     Invoke-RestMethod -Uri "http://localhost:1818/runtime/experiments/<session_id>/recover" -Method Post
     ```
   - Runtime sẽ đọc biên nhận đột biến và tự động patch Service `user-service` đưa `targetPort` về `9090`.
2. **Khắc phục Thủ công SRE Fallback (Patch Trực Tiếp K8s Service)**:
   - Thực hiện lệnh patch JSON để đưa `targetPort` trở về `9090`:
     ```powershell
     kubectl patch svc user-service -n test-social-network --type='json' -p='[{"op": "replace", "path": "/spec/ports/0/targetPort", "value": 9090}]'
     ```
   - Kiểm tra lại cấu hình cổng sau khi patch:
     ```powershell
     kubectl get svc user-service -n test-social-network -o jsonpath='{.spec.ports[0].targetPort}'
     # Kết quả mong đợi: 9090
     ```
3. **Xác Minh Phục Hồi (Verification)**:
   - Gửi request vào Social Network Frontend qua NodePort `32011`:
     ```powershell
     Invoke-WebRequest -Uri "http://localhost:32011/" -UseBasicParsing
     ```
   - Kiểm tra tỷ lệ thành công của baseline traffic phục hồi `>= 0.95`.
   - Cảnh báo trong Alertmanager tự động chuyển sang `RESOLVED`.
   - Xác nhận trạng thái target trong Runtime chuyển về `READY`.
