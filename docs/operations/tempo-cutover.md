# Tempo tracing

Tempo là backend trace duy nhất của AIOps-ITS:

Ứng dụng AIOpsLab → Alloy trong namespace → Alloy local → Tempo.

## Phần đã gỡ

- Parser/API adapter Jaeger, Cloud compatibility provider và alias cũ.
- Nhánh chọn backend, fixture/test wire JSON và cấu hình chuyển tiếp `.tempo.yaml`.
- Query gateway NodePort 32003/32004 và hai deployment Jaeger trên cluster.

Cấu hình chính: `config/lab/telemetry_sources.yaml`. Mỗi endpoint bắt buộc có
application/environment; namespace lấy từ mapping bất biến. Kết quả trace được
kiểm tra lại scope trước khi vào target tool, topology hoặc RCA.

## Giao thức ứng dụng

SDK OpenTracing/Jaeger của benchmark vẫn gửi UDP Thrift 6831. Alloy nhận giao
thức này và xuất OTLP. DNS Service `jaeger` chỉ trỏ Alloy, không còn query API
hoặc backend lưu trữ Jaeger. Giữ receiver cho đến khi thay SDK của ứng dụng.

Catalog ánh xạ `nginx-web-server` sang `nginx-thrift`. Adapter xử lý trace ID
ngắn từ Tempo bằng cách bổ sung số 0 ở đầu, giữ đủ ID khi tạo evidence.

## Cài đặt và redeploy

```powershell
docker compose -f infra/local/compose.yaml up -d prometheus tempo loki alloy
kubectl apply -k infra/aiopslab/observation/tempo/hotel
kubectl apply -k infra/aiopslab/observation/tempo/social
```

Runtime adapter tự áp dụng lại overlay sau khi upstream redeploy ứng dụng:
thay toàn bộ selector/cổng của Service ingest, chờ collector ready rồi gỡ
backend upstream tạo lại. Installer observation dùng cùng cấu hình. Chỉ apply
YAML có thể còn giữ field do Helm sở hữu; cần bước thay selector/cổng này khi
chuyển từ deployment cũ. Runtime image và Compose có chứa/mount các asset đó.

Gateway Social dùng targetPort 8080. Collector xuất tới
`http://host.docker.internal:4318`; thay địa chỉ nếu mạng khác Docker Desktop/Kind.
Collector gắn application/environment/namespace, với environment `benchmark`.

Tempo lưu `/var/tempo` trong volume `tempo_data`, retention 24 giờ. Không dùng
`down -v` nếu cần giữ trace; sao lưu container cũ trước khi chuyển volume.

## Kiểm chứng ngày 2026-10-15

- 266 test tập trung qua; hai bài live Hotel/Social cùng qua sau khi gỡ Jaeger.
- Traffic HTTP thật từ cả hai ứng dụng đã tạo trace đọc được qua adapter Tempo
  và dựng được cạnh parent-child có evidence, đúng scope.
- Trace Hotel vẫn đọc được sau restart container Tempo từ volume hiện tại.
- Hai namespace không còn deployment Jaeger; Service ingest không mở 16686.

Chạy lại sau khi có traffic xuyên dịch vụ trong 5 phút gần nhất:

```powershell
$env:TEMPO_CUTOVER_URL = 'http://localhost:3200'
.venv/Scripts/python.exe -m pytest tests/live/test_tempo_cutover.py -o addopts=--import-mode=importlib -q
```

Bài live không gọi LLM hoặc tiêm lỗi, không thay thế nghiệm thu toàn bộ RCA.
Observer `TraceAPI` riêng trong cây AIOpsLab upstream bị Git-ignore vẫn dùng
Jaeger query API và không tương thích stack Tempo-only. Dùng adapter của
AIOps-ITS ở trên để đọc trace; SDK/vendored của ứng dụng không bị xóa.
