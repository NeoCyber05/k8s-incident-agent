---
id: rb-http-5xx-spikes-01
title: "Xử Lý Đột Biến Lỗi HTTP 5xx Và Tăng Độ Trễ (High Latency)"
service: "payment-service"
symptoms:
  - "HighHttp5xxRate"
  - "5xx_rate_high"
  - "HttpRequests5xxRate"
  - "HTTP 500 Internal Server Error"
tags: ["http", "api", "latency", "5xx", "gateway"]
severity: "critical"
required_permissions: ["k8s:pods:get", "k8s:deployments:scale", "ingress:logs:read"]
verified_date: "2026-08-20"
author: "team-sre@company.com"
---

# Tóm Tắt Sự Cố
Quy trình xử lý khi tỷ lệ lỗi HTTP 5xx của dịch vụ tăng vọt và latency p99 vượt quá ngưỡng SLA.

## Các Bước Chẩn Đoán Ban Đầu (5 Phút Đầu)
1. Xác định endpoint nào bị lỗi 5xx nhiều nhất thông qua query metric `http_requests_5xx_rate`.
2. Kiểm tra log lỗi chi tiết qua Loki bằng template `error_logs` để tìm nguyên nhân: downstream timeout, unhandled exception hay quá tải CPU.
3. Kiểm tra xem có đợt deployment mới nào gần đây không (Correlation with deploy event).

## Các Bước Khắc Phục (Remediation)
1. Nếu lỗi xảy ra ngay sau release bản mới: Lập tức thực hiện Rollback về phiên bản ổn định trước đó.
2. Nếu do quá tải tài nguyên (CPU/Memory cao): Tăng số lượng replicas (Scale out pod).
3. Nếu do service phụ thuộc (downstream) bị nghẽn: Kích hoạt circuit breaker để tránh cascading failure lan rộng toàn hệ thống.
