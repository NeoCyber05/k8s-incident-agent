# Runbook Diễn Tập & Trình Diễn Mô Phỏng Sự Cố (Company Simulation Demo)

Tài liệu này hướng dẫn chi tiết quy trình chuẩn bị, kịch bản thuyết trình (Presenter Script), vận hành diễn tập và khắc phục sự cố cho **10 kịch bản demo** thuộc hai miền **Cloud (Ứng dụng thật)** và **IoT (Thiết bị mô phỏng phát telemetry thật)**, bao gồm cả các kịch bản dự báo sớm (Predictive).

---

## 1. Tổng Quan & Nguyên Tắc Cốt Lõi

Trang Mô phỏng có hai bộ: **AIOpsLab** và **ITS Demo**. ITS Demo gộp 6 kịch bản IoT và 2 kịch bản dự báo; không còn bộ ITS Predictive Demo riêng.

### Phân Định Rõ Ràng Nguồn Dữ Liệu
- **Cloud Lab Thật (C01, C02):** Chạy trực tiếp trên cụm ứng dụng vi dịch vụ thực tế (Hotel Reservation, Social Network). Sự cố tác động vào cấu hình Kubernetes Service, targetPort hoặc container image thật.
- **IoT Telemetry Mô Phỏng (I01 - I06, P01, P02):** Thiết bị ITS (tủ kỹ thuật, camera, cảm biến môi trường) được mô phỏng vật lý bởi `FieldSimulator`, nhưng phát telemetry số đo theo thời gian thực vào hệ thống thu thập, Prometheus, Alertmanager và công cụ phân tích RCA thật.
- **Không Giả Lập Kết Quả:** Tiến độ trên Timeline dựa 100% vào bằng chứng quan sát thực tế (Observed Evidence), không sử dụng thanh tiến độ ảo tăng theo thời gian (No fake timer progress). Missing metrics được giữ nguyên trạng thái vắng mặt, không tự ý gán bằng 0.

### Thứ Tự Demo Khuyến Nghị
Thứ tự khuyến nghị sau khi hệ thống đã được chuẩn bị và diễn tập:
$$\mathbf{C02} \longrightarrow \mathbf{P01} \longrightarrow \mathbf{P02 \text{ (hoặc } I04)}$$

1. **C02 (Cloud - Social Network TargetPort Mismatch):** Mở đầu trực quan, minh họa khả năng phát hiện lỗi hạ tầng mạng Kubernetes và khoanh vùng nguyên nhân gốc rễ (RCA) trong môi trường microservices phức tạp.
2. **P01 (Predictive - ITS Cabinet Thermal Forecast):** Điểm nhấn công nghệ với mô hình hồi quy tuyến tính `robust_linear`, cảnh báo nguy cơ quá nhiệt trước khi chạm ngưỡng nguy hiểm 65°C kèm dải tin cậy (prediction interval) và ETA, mở ra cơ hội can thiệp phòng ngừa (prevention).
3. **P02 (Predictive - UPS Exhaustion) hoặc I04 (IoT - Water Level Rise):** Trình diễn kịch bản vận hành thực tế tại hiện trường (mất điện lưới dự báo cạn pin, hoặc cảnh báo nguy cơ ngập lụt đô thị).

---

## 2. Công Cụ Diễn Tập Tự Động (Rehearsal Harness)

Hệ thống cung cấp kịch bản kiểm tra an toàn `scripts/rehearse_company_demo.py` với hai chế độ:
- **Preflight (Chỉ đọc):** Kiểm tra catalog, độ sẵn sàng (Readiness), active runs và in ra manifest chi tiết kèm mã băm SHA-256.
- **Execute (Thực thi an toàn):** Chỉ thực thi khi có cờ `--execute` và mã băm `--approved-manifest-sha256` khớp chính xác.

### Lệnh Kiểm Tra Preflight (Chỉ đọc)
```powershell
uv run python scripts/rehearse_company_demo.py --suite aiopslab --scenario k8s_target_port_misconfig
```

### Lệnh Thực Thi Diễn Tập (Cần mã băm được duyệt)
```powershell
# Ví dụ thực thi với mã băm SHA-256 lấy từ bước preflight:
uv run python scripts/rehearse_company_demo.py `
  --suite aiopslab `
  --scenario k8s_target_port_misconfig `
  --execute `
  --approved-manifest-sha256 <SHA256_TỪ_PREFLIGHT>
```

Báo cáo chi tiết dạng JSON nguyên tử sẽ được lưu tự động vào `plans/reports/company-demo/` và tự động che giấu (redact) các thông tin nhạy cảm (tokens, keys, secrets).

---

## 3. Các Bước Chuẩn Bị Trước Buổi Demo (Pre-Demo Checklist)

Thời gian chờ bên dưới tính từ khi fault injection được xác nhận (`OBSERVING`), không tính `WAITING_FOR_TARGET`. Chờ target/baseline tối đa 300 giây; cảm biến đứng số có ngân sách cảnh báo 480 giây, dự báo nhiệt 1200 giây.

### 3.1. Khởi động hệ thống
1. Kiểm tra các dịch vụ cơ bản qua Docker Compose:
   ```powershell
   docker compose ps
   ```
2. Đảm bảo Prometheus (`http://localhost:9090`), Alertmanager (`http://localhost:9093`) và ITS Simulator (`http://localhost:8001`) đang ở trạng thái Healthy.
3. Khởi động Web UI và Backend:
   ```powershell
   uv run uvicorn aiops_its.apps.api:app --reload --port 8000
   pnpm --dir src/web dev
   ```

Để chạy P01, bật cả profile `smart-alerting`; lab worker phải truy cập được Prometheus/Alertmanager/simulator bằng địa chỉ nội bộ container. Sau khi cập nhật mã hoặc cấu hình, cần nạp lại các dịch vụ bị ảnh hưởng trước khi diễn tập.

### 3.2. Chuẩn bị đặc biệt cho kịch bản Dự Báo P01 (Bắt buộc)
> [!IMPORTANT]
> Thuật toán `robust_linear` của P01 yêu cầu dữ liệu lịch sử chuỗi thời gian thực tế để tính toán ít nhất 20 điểm gốc hindcast (hindcast origins) và đánh giá độ ổn định của đường xu hướng.
> **Yêu cầu:** Simulator cần được bật và thu thập telemetry bình thường trước buổi demo tối thiểu **90 phút, và chỉ bắt đầu khi readiness báo lịch sử/quality gate READY**. Tuyệt đối không dùng dữ liệu dựng sẵn (fixture) vì hệ thống sẽ từ chối xác nhận nếu thiếu bằng chứng lịch sử Prometheus thực tế.

---

## 4. Chi Tiết 10 Kịch Bản & Kịch Bản Thuyết Trình (Presenter Script)

### C01: Hotel Reservation - Application Misconfiguration
- **Mã kịch bản:** `aiopslab` / `misconfig_app_hotel_res`
- **Miền:** Cloud (Microservices) | **Thời gian chờ dự kiến:** 60 – 120s
- **Hiện tượng:** Dịch vụ Geo của ứng dụng đặt phòng khách sạn bị cấu hình sai biến môi trường kết nối cơ sở dữ liệu MongoDB.
- **Diễn biến:** Các truy vấn tìm kiếm khách sạn trả về mã lỗi HTTP 500. Workload gặp lỗi, xuất hiện log lỗi database.
- **Bằng chứng quan sát:** Tỷ lệ lỗi HTTP 500 trên Geo service, error logs dạng JSON.
- **Presenter Script:**
  > *"Chúng ta bắt đầu với C01 trên cụm microservices Hotel Reservation. Khi kích hoạt kịch bản, cấu hình kết nối database của dịch vụ Geo bị thay đổi sai lệch. Hãy quan sát trên màn hình: lưu lượng tìm kiếm lập tức ghi nhận tỷ lệ lỗi HTTP 500 tăng vọt. Công cụ quan sát bắt được sự kiện bất thường, và thuật toán RCA xác định chính xác nguyên nhân gốc rễ nằm ở tham số cấu hình kết nối MongoDB thay vì lỗi đường truyền mạng. Giờ tôi nhấn nút 'Khôi phục', cấu hình đúng được nạp lại, dịch vụ phục hồi và cảnh báo chuyển sang trạng thái Resolved."*

---

### C02: Social Network - Kubernetes TargetPort Mismatch
- **Mã kịch bản:** `aiopslab` / `k8s_target_port_misconfig`
- **Miền:** Cloud (Kubernetes) | **Thời gian chờ dự kiến:** 60 – 90s
- **Hiện tượng:** Kubernetes Service của `user-service` bị sửa đổi cấu hình sai `targetPort` (lệch với cổng container 9090).
- **Diễn biến:** Endpoint Kubernetes của user-service không khả dụng. Lưu lượng đăng bài viết (compose-post) thất bại do không thể xác thực người dùng.
- **Bằng chứng quan sát:** Endpoint slice vắng mặt, tỷ lệ lỗi kết nối service-to-service, giao dịch đăng bài thất bại.
- **Presenter Script:**
  > *"Đây là kịch bản mở đầu lý tưởng C02. Trong môi trường Kubernetes, một thay đổi nhầm lẫn về cổng targetPort của user-service khiến toàn bộ luồng đăng bài viết của mạng xã hội bị tê liệt. Hệ thống phân biệt rất rõ đây là sự cố kết nối hạ tầng tầng mạng Kubernetes (Network Endpoint Unavailable) chứ không phải lỗi logic ứng dụng hay database. Ngay sau khi bấm Khôi phục, targetPort được hoàn trả về cổng 9090, các endpoint Pod được kích hoạt trở lại và giao dịch đăng bài thành công ngay lập tức."*

---

### I01: CB-01 - Mất Điện Lưới, UPS Cạn Sau 60 Giây
- **Mã kịch bản:** `iot-demo` / `power_ups_cascade`
- **Miền:** IoT (Thiết bị hiện trường) | **Thời gian chờ dự kiến:** 60 – 75s
- **Hiện tượng:** Tủ kỹ thuật CB-01 mất điện lưới. Pin UPS dự phòng chỉ còn 5% dung lượng (tương đương khoảng 60s duy trì).
- **Diễn biến:** Cảnh báo mất nguồn lưới kích hoạt trước. Pin giảm dần về 0. Sau 60 giây, khi UPS cạn kiệt, các thiết bị phía sau tủ (CAM-01, CAM-02, IOT-01) đồng thời chuyển sang trạng thái Offline.
- **Bằng chứng quan sát:** `its_cabinet_power_supply_ok` = 0, `its_cabinet_ups_battery_ratio` giảm về 0, `its_device_up` chuyển sang 0 đồng loạt trên các thiết bị thuộc CB-01.
- **Presenter Script:**
  > *"Tại hiện trường giao thông thông minh, tủ CB-01 tại nút giao bị mất điện lưới. Vì pin dự phòng chỉ còn 5%, hệ thống phát cảnh báo mất điện lưới ngay ở giây thứ 15. Đúng 60 giây sau khi pin cạn kiệt, 2 camera và cảm biến đếm xe phía sau tủ đồng loạt mất tín hiệu. Timeline thể hiện rõ mối quan hệ nhân quả: sự cố bắt nguồn từ nguồn điện tủ, không phải do từng camera bị hỏng độc lập. Người vận hành chỉ cần cấp lại nguồn điện lưới cho tủ thay vì cử kỹ thuật viên đi kiểm tra từng camera."*

---

### I02: CB-01 - Đứt Đường Truyền Uplink, Tủ Vẫn Có Điện
- **Mã kịch bản:** `iot-demo` / `uplink_isolation`
- **Miền:** IoT | **Thời gian chờ dự kiến:** 45 – 60s
- **Hiện tượng:** Đường truyền cáp quang uplink từ tủ CB-01 về trung tâm bị ngắt kết nối, nhưng nguồn điện lưới của tủ vẫn hoạt động tốt.
- **Diễn biến:** Nhóm thiết bị phía sau tủ mất liên lạc về trung tâm giám sát, nhưng chỉ số nguồn của tủ vẫn bình thường.
- **Bằng chứng quan sát:** Cảnh báo `ITSUplinkDown` phát sinh; `its_cabinet_power_supply_ok` vẫn bằng 1.
- **Presenter Script:**
  > *"Điểm mấu chốt của kịch bản I02 là phân biệt giữa mất điện và mất truyền thông. Tủ CB-01 bị đứt đường truyền uplink: toàn bộ thiết bị mất kết nối nhưng cảm biến nguồn tủ vẫn báo OK. Hệ thống cô lập chính xác nguyên nhân ở đường truyền uplink, tránh việc điều phối nhầm đội thợ điện lực tới hiện trường."*

---

### I03: CAM-05 - Treo Luồng Video Camera, PoE Còn Nguồn
- **Mã kịch bản:** `iot-demo` / `camera_stream_hang`
- **Miền:** IoT | **Thời gian chờ dự kiến:** 30 – 45s
- **Hiện tượng:** Luồng RTSP video trên camera CAM-05 bị treo, nhưng cổng PoE của switch vẫn cấp nguồn và kết nối mạng ping vẫn thông.
- **Diễn biến:** Hệ thống phát hiện mất luồng hình ảnh. Hành động khắc phục tự động là khởi động lại cổng PoE (PoE cycle reboot).
- **Bằng chứng quan sát:** RTSP frame rate = 0, ping round-trip vẫn có, switch port PoE consumption ổn định.
- **Presenter Script:**
  > *"Camera giám sát CAM-05 bị treo module xử lý hình ảnh (RTSP stream freeze) dù phần cứng vẫn nhận nguồn PoE. Hệ thống phát hiện bất thường từ chỉ số suy giảm luồng video và đề xuất hành động khởi động lại cổng PoE từ xa. Sau khi kích hoạt khôi phục, cổng PoE được reset, camera khởi động lại và luồng video được phục hồi mà không cần kỹ thuật viên leo cột."*

---

### I04: SENS-WL-01 - Mực Nước Tăng Vượt Ngưỡng Báo Động
- **Mã kịch bản:** `iot-demo` / `water_level_rise`
- **Miền:** IoT Cảm biến | **Thời gian chờ dự kiến:** khoảng 90–120s để xuất hiện cảnh báo critical
- **Hiện tượng:** Cảm biến mực nước thủy văn phát hiện mực nước dâng với tốc độ 0.01 m/s vượt ngưỡng an toàn 0.6 m.
- **Diễn biến:** Cảnh báo nguy cơ môi trường kích hoạt (`ITSDeviceMetricCritical`, meaning=environment).
- **Bằng chứng quan sát:** `its_device_water_level_m` tăng dần vượt 0.6m; chỉ số sức khỏe của thiết bị (device health) vẫn ở mức tốt 100%.
- **Presenter Script:**
  > *"Trong quản lý ngập lụt đô thị, kịch bản I04 mô phỏng mực nước dâng cao. Hệ thống thông minh ở chỗ: phân biệt rõ ràng giữa 'thiết bị gặp sự cố' và 'môi trường có nguy cơ'. Mực nước tăng vượt ngưỡng kích hoạt cảnh báo ngập lụt, nhưng điểm sức khỏe của cảm biến vẫn đạt 100% vì cảm biến hoạt động hoàn toàn bình thường, ngăn ngừa việc hệ thống tự động reboot thiết bị vô lý."*

---

### I05: SENS-ENV-01 - Cảm Biến Đứng Số Đo, Dữ Liệu Cũ Dần
- **Mã kịch bản:** `iot-demo` / `sensor_sample_stuck`
- **Miền:** IoT Chất lượng dữ liệu | **Thời gian chờ dự kiến:** **> 300s (khoảng 330s)**
- **Hiện tượng:** Cảm biến môi trường bị kẹt giá trị số đo, timestamp thu thập mới nhưng dữ liệu không thay đổi và `data_age_seconds` tăng liên tục.
- **Diễn biến:** Sau 300 giây cùng thời gian debounce 30s của Prometheus rule, cảnh báo chất lượng dữ liệu được kích hoạt.
- **Bằng chứng quan sát:** `data_age_seconds > 300`, giá trị số đo đứng yên không có biến thiên tự nhiên.
- **Presenter Script:**
  > *"Kịch bản I05 kiểm tra độ tin cậy của dữ liệu IoT. Một cảm biến bị đứng số đo rất nguy hiểm vì thoạt nhìn hệ thống vẫn nhận được dữ liệu. Lưu ý rằng kịch bản này có cửa sổ thời gian chờ thiết kế là 300 giây cộng 30 giây debounce để loại trừ các khoảng thời gian giá trị đo ổn định tự nhiên. Sau hơn 5 phút, hệ thống chính thức đánh dấu dữ liệu STALE và phát cảnh báo chất lượng dữ liệu."*

---

### I06: its-devices - Collector Gián Đoạn, Dữ Liệu Mất Độ Tươi
- **Mã kịch bản:** `iot-demo` / `collector_gap`
- **Miền:** IoT Thu thập | **Thời gian chờ dự kiến:** khoảng 90–120s khi collector ngừng poll
- **Hiện tượng:** Bộ thu thập dữ liệu `its-devices` bị gián đoạn tiến trình cào dữ liệu (scrape stall).
- **Diễn biến:** Các số đo bị mất độ tươi trên diện rộng. Cảnh báo `ITSCollectorDown` xuất hiện.
- **Bằng chứng quan sát:** `its_collector_last_poll_timestamp_seconds` dừng cập nhật, thời gian trễ tăng vượt ngưỡng 60s.
- **Presenter Script:**
  > *"Khi tiến trình Collector gặp sự cố, toàn bộ dữ liệu thiết bị ngoại vi ngừng cập nhật. Hệ thống nhận diện đây là sự cố tại tầng thu thập dữ liệu (Collector Gap) thay vì kết luận sai lầm rằng hàng loạt thiết bị đồng thời bị mất điện hay hỏng hóc."*

---

### P01: CB-01 - Dự Báo Tăng Nhiệt Độ Tủ ITS Trước Khi Vượt Ngưỡng 65°C
- **Mã kịch bản:** `iot-demo` / `thermal_forecast_prevention`
- **Miền:** Dự báo thông minh (Smart Forecast) | **Thời gian chờ dự kiến:** khoảng 8–12 phút sau tiêm lỗi, khi lịch sử đã READY (ước tính; cần diễn tập E2E)
- **Hiện tượng:** Tải nhiệt trong tủ tăng dần với tốc độ 2.0°C/phút hướng tới ngưỡng tới hạn 65°C.
- **Diễn biến:** Thuật toán hồi quy `robust_linear` tính toán độ dốc (slope) và phát hiện xu hướng vượt ngưỡng ở chân trời 1800 giây. Cảnh báo `ITSCabinetThermalForecastPredicted` phát ra khi nhiệt độ thực tế mới chỉ ở mức 48–52°C (< 65°C), cung cấp khoảng thời gian đón đầu (Lead Time > 0).
- **Bằng chứng quan sát:** `PredictionEvidence` với các trường: `slope_per_second`, `central_eta_seconds`, dải tin cậy `prediction_lower` - `prediction_upper`.
- **Presenter Script:**
  > *"Đây là kịch bản dự báo nổi bật P01. Khi tải nhiệt của tủ CB-01 tăng dần, nếu chỉ dựa vào ngưỡng tĩnh 65°C thì chúng ta sẽ phải chờ đến khi sự cố sắp xảy ra mới biết. Nhưng ở đây, thuật toán robust_linear liên tục khớp mô hình trên dữ liệu sạch của Prometheus. Ngay khi nhiệt độ mới chỉ 50°C—hoàn toàn an toàn—hệ thống đã tính ra ETA chạm ngưỡng là 420 giây và phát cảnh báo dự báo kèm dải tin cậy. Người vận hành có thể nhấn 'Can thiệp sớm' để điều chỉnh tản nhiệt, ngăn ngừa sự cố xảy ra hoàn toàn mà không làm gián đoạn bất kỳ thiết bị nào."*

---

### P02: CB-02 - Dự Báo Cạn Kiệt Pin UPS Trước Khi Thiết Bị Offline
- **Mã kịch bản:** `iot-demo` / `ups_forecast_prevention`
- **Miền:** Dự báo tuyến tính PromQL | **Thời gian chờ dự kiến:** 60 – 90s
- **Hiện tượng:** Mất điện lưới với dung lượng pin UPS còn 30%. Hàm `predict_linear()` trong PromQL ngoại suy thời điểm pin cạn kiệt.
- **Diễn biến:** Cảnh báo `ITSCabinetUpsExhaustionPredicted` kích hoạt trong khi tất cả các camera phía sau tủ vẫn đang hoạt động bình thường trên nguồn pin.
- **Bằng chứng quan sát:** Đường dốc phóng điện của pin UPS, cảnh báo dự báo kích hoạt, trạng thái thiết bị con vẫn là `up`.
- **Presenter Script:**
  > *"Trong kịch bản P02, khi lưới điện mất nhưng UPS còn 30% pin, các camera vẫn đang ghi hình bình thường. Nhờ hàm dự báo tuyến tính trong PromQL, hệ thống dự tính chính xác thời điểm cạn pin và phát cảnh báo khẩn cấp trước. Điều này giúp đội kỹ thuật có đủ thời gian điều máy phát điện tới ứng cứu trước khi camera ngừng hoạt động."*

---

## 5. Quy Trình Khôi Phục & Xử Lý Sự Cố (Troubleshooting)

### 5.1. Nút Khôi Phục Trên Giao Diện (UI Recovery)
Trong suốt quá trình demo, hệ thống giữ trạng thái lỗi (`hold_for_demo = True`, mặc định 600 giây) để người thuyết trình giải thích. Sau khi hoàn thành giải thích:
1. Nhấn nút **Khôi phục (Recover)** trên giao diện web `/lab`.
2. Hệ thống phát lệnh thu hồi lỗi đến đúng chủ sở hữu (Owner token).
3. Hệ thống chỉ công nhận phiên thành công khi:
   - Nhận được ít nhất **2 mẫu quan sát bình thường độc lập** cách nhau tối thiểu 5 giây sau thời điểm bắt đầu phục hồi.
   - Cảnh báo tương ứng trong Alertmanager đã chuyển về trạng thái **Resolved**.

### 5.2. Khôi Phục Cưỡng Bức Bằng CLI Khi Gặp Sự Cố Treo
Nếu giao diện bị mất kết nối hoặc phiên diễn tập bị gián đoạn, sử dụng CLI để giải phóng phiên và đưa simulator về trạng thái bình thường:
```powershell
# Khôi phục toàn bộ trạng thái simulator hiện trường:
.\scripts\its-scenario.ps1 recover
```

### 5.3. Xử Lý Lỗi Thiếu Điều Kiện (Readiness Blocked)
Nếu trang `/lab` hiển thị thông báo kịch bản bị khóa (Disabled):
- **Cloud scenarios:** Kiểm tra kết nối cụm Kubernetes và ứng dụng mẫu:
  ```powershell
  kubectl get pods -n default
  ```
- **IoT scenarios:** Kiểm tra endpoint simulator:
  ```powershell
  curl http://localhost:9106/state
  ```
- **Predictive P01:** Kiểm tra telemetry lịch sử của tủ CB-01 trong Prometheus:
  ```promql
  smart_monitor_data_ready{monitor_id="cabinet-thermal-forecast",entity_id="CB-01",segment="simulator"}
  ```
  Chỉ bắt đầu khi metric bằng 1 và readiness của kịch bản đạt. Monitor nhiệt simulator dùng cửa sổ fit 20 phút, horizon 30 phút, ít nhất 20 hindcast origins và 3 lần xác nhận liên tiếp; thời gian warm-up còn phụ thuộc độ đầy đủ/chất lượng dữ liệu. Không backfill lịch sử để vượt gate.
