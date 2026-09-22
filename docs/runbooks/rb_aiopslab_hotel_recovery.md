---
id: rb-aiopslab-hotel-recovery-01
title: "Khôi Phục Sự Cố Sai Cấu Hình MongoDB Ứng Dụng Hotel Reservation (Geo Service)"
service: "hotel-reservation"
symptoms:
  - "AIOpsLabHotelGeoMisconfigured"
  - "HttpRequests5xxRateHigh"
  - "MongoServerError"
  - "GeoServiceConnectionTimeout"
tags: ["hotel-reservation", "geo-service", "mongodb", "misconfig", "aiopslab"]
severity: "critical"
required_permissions: ["k8s:deployments:get", "k8s:deployments:patch", "k8s:pods:log", "aiopslab:experiment:recover"]
verified_date: "2026-09-14"
author: "team-sre@aiops-its.local"
---

# Tóm Tắt Sự Cố
Sự cố xảy ra khi kịch bản `misconfig_app_hotel_res` làm sai lệch biến môi trường kết nối cơ sở dữ liệu MongoDB trong Deployment `geo` của namespace `test-hotel-reservation`.
Dịch vụ `geo` không thể kết nối tới MongoDB, dẫn đến các truy vấn tìm kiếm khách sạn từ frontend bị lỗi HTTP 500 hàng loạt.

## Các Bước Chẩn Đoán Ban Đầu (5 Phút Đầu)
1. **Kiểm tra Cảnh báo Prometheus/Alertmanager**:
   - Truy vấn Alertmanager tại NodePort `32001` hoặc container Prometheus tại `32000`.
   - Alert firing: `AIOpsLabHotelGeoMisconfigured` với label `application="hotel-reservation"`.
2. **Kiểm tra Tỷ lệ Lỗi HTTP trên Frontend**:
   - Thực hiện query Prometheus:
     ```promql
     sum(rate(http_requests_total{namespace="test-hotel-reservation", status=~"5.."}[1m])) 
     / sum(rate(http_requests_total{namespace="test-hotel-reservation"}[1m]))
     ```
   - Xác nhận tỷ lệ lỗi vượt ngưỡng 10%.
3. **Kiểm tra Logs Chi Tiết trong Loki**:
   - Truy vấn Loki qua endpoint `:32002`:
     ```logql
     {namespace="test-hotel-reservation", app="geo"} |= "MongoServerError" or |= "connection timeout"
     ```
   - Quan sát chuỗi kết nối sai định dạng hoặc timeout kết nối tới mongo-geo.
4. **Kiểm tra Cấu hình Deployment Geo**:
   ```powershell
   kubectl get deployment geo -n test-hotel-reservation -o jsonpath='{.spec.template.spec.containers[0].env}'
   ```

## Quy Trình Khắc Phục (Remediation)
1. **Khắc phục Tự động Qua AIOpsLab Runtime API (Khuyến nghị)**:
   - Nếu kịch bản đang trong Scenario Session, gọi API bồi hoàn của runtime:
     ```powershell
     Invoke-RestMethod -Uri "http://localhost:1818/runtime/experiments/<session_id>/recover" -Method Post
     ```
   - Chờ `recovery_status == "SUCCEEDED"` và target trở về trạng thái `READY`.
2. **Khắc phục Thủ công SRE Fallback (Nếu Runtime không phản hồi)**:
   - Khôi phục lại biến môi trường cấu hình MongoDB chuẩn của Geo service:
     ```powershell
     kubectl set env deployment/geo -n test-hotel-reservation MONGO_PATH="geo-mongo:27017"
     ```
   - Chờ pod Geo rollout hoàn tất:
     ```powershell
     kubectl rollout status deployment/geo -n test-hotel-reservation --timeout=60s
     ```
3. **Xác Minh Phục Hồi (Verification)**:
   - Gửi yêu cầu kiểm tra tới Hotel Frontend:
     ```powershell
     Invoke-WebRequest -Uri "http://localhost:32010/" -UseBasicParsing
     ```
   - Đảm bảo tỷ lệ thành công baseline đạt `>= 0.95`.
   - Xác nhận cảnh báo trong Alertmanager chuyển sang trạng thái `RESOLVED`.
   - Kiểm tra `release_identity` được bảo toàn (`after == before`).
