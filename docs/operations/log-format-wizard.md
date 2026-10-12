# Thêm định dạng log bằng wizard

Trang **Hệ thống → Định dạng log** (`/settings/log-formats`) cần integrations admin token (giống trang Mô hình AI).

1. **Thêm định dạng log** → dán tối đa 64 KB log mẫu (hoặc tải file) → **Phân tích**. Log nhiều dòng (stack trace Java/Python) được gom theo "dòng đầu bản ghi".
2. Chọn định dạng nhận dạng được, sửa biểu thức nếu cần; bảng xem trước dùng đúng parser của RCA. Bản ghi không khớp được tô đỏ. Regex chạy quá 2 giây trên mẫu bị từ chối.
3. Nếu không nhận dạng được: tick đồng ý rồi bấm **Thử AI** — tối đa 10 bản ghi đã che thông tin nhạy cảm được gửi tới provider đang cấu hình.
4. Map trường thời gian / mức độ / nội dung / loại sự kiện và bảng quy đổi mức độ.
5. Đặt `log_type`, chọn service, **Lưu profile**. RCA dùng profile ngay (API và rca-worker tự nạp lại qua change stream, dự phòng polling 60 giây).
6. Copy snippet Alloy / OTel Collector / Fluent Bit / curl để nguồn log gửi về với nhãn `service`, `environment`, `log_type` đúng. Địa chỉ trong snippet lấy từ `LOG_INGEST_LOKI_PUSH_URL` và `LOG_INGEST_OTLP_HTTP_URL`.

Profile có sẵn trong `config/log_profiles.yaml` chỉ đọc; dùng **Dùng làm mẫu** để tạo bản tuỳ chỉnh. Binding service trong `config/service_catalog.yaml` và `service_defaults` của YAML luôn được ưu tiên hơn binding tạo từ wizard.

Tắt watcher: `LOG_PROFILE_WATCH_ENABLED=false` (khi đó profile mới chỉ có hiệu lực ở process đã lưu cho tới khi restart).
