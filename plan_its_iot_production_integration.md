# Kế Hoạch: Tích Hợp Thiết Bị IoT/ITS Thật Vào aiops-its + Kịch Bản Demo Phần Cứng (v2)

> **Mục tiêu**: Thêm một "tủ ITS thật" (camera RTSP, ESP32 giám sát tủ, STM32 mô phỏng bộ điều khiển đèn, relay ngắt nguồn) chạy **song song** với các site mô phỏng, đi đúng luồng **Collector → Prometheus → Alertmanager → aiops-its (LangGraph RCA) → Telegram (phê duyệt) → Relay**. Ngân sách phần cứng mua thêm **< 2 triệu VNĐ** (dự kiến ~1,4–1,8 triệu; phương án tiết kiệm ~1,0–1,3 triệu).
>
> **Thay đổi so với v1**: sửa 3 lỗi logic (test mất nguồn, test rút cáp, store-and-forward), bám đúng schema/endpoint hiện có, chọn MQTT thay vì Modbus, tách collector khỏi simulator, không để credential trong topology. Plan này là phần mở rộng của `its-iot-integration-plan.md` §Phase 6 — khi xong nên gộp vào đó.

---

## 1. Hiện Trạng — Cái Gì Đã Có, Cái Gì Thiếu

| Thành phần | Trạng thái | Vị trí |
|---|---|---|
| Hợp đồng `DeviceSource` / `FieldSnapshot` | ✅ Có | `its/collector/sources.py`, `its/readings.py` |
| Exporter Prometheus (:9105) | ✅ Có, nhưng **nhúng trong simulator** | `its/collector/exporter.py`, `its/simulator/__main__.py:56` |
| Scrape job `its-devices` → `its-simulator:9105` | ✅ Có | `infra/local/prometheus/prometheus.yml:63` |
| 14 alert rule ITS (+ `ITSCollectorDown` theo `job`) | ✅ Có | `infra/local/prometheus/its_rules.yml` |
| Alertmanager → `http://aiops-its-api:8000/api/v1/webhooks/alertmanager` (Bearer) | ✅ Có | `infra/local/alertmanager/alertmanager.yml` |
| Inhibition theo đồ thị (tủ mất nguồn → camera là symptom) | ✅ Có | `its/inhibition.py`, `config/its_inhibition.yaml` |
| Action `its_reset_poe_port`, `its_reboot_device`, `its_create_field_work_order` + policy + verify `its_device_up` | ✅ Có | `actions/registry.py:341-368`, `actions/executors/its.py` |
| Nút Telegram Phê duyệt / Từ chối | ✅ Có | `telegram_chat/action_presenter.py:161` |
| `ItsFieldClient` gọi `POST /devices/{id}/actions/{action}` | ✅ Có — **chỉ trỏ tới simulator** (`ITS_SIMULATOR_URL`) | `its/field_client.py` |
| Adapter thiết bị thật (RTSP probe, MQTT) | ❌ Thiếu | — |
| Process collector độc lập + API điều khiển thiết bị thật | ❌ Thiếu | — |
| Broker MQTT, dependency MQTT | ❌ Thiếu | `compose.yaml`, `pyproject.toml` |
| Biểu diễn "không đọc được tủ" (`CabinetReading` không có `reachable`) | ❌ Thiếu | `its/readings.py:34` |
| Site đánh dấu nguồn telemetry thật/mô phỏng | ❌ Thiếu — parser chỉ giữ `route` của site, bỏ attributes của switch | `its/topology.py:345-405` |
| Firmware ESP32 / STM32 / ESP32-CAM | ❌ Thiếu | — |

**Kết luận**: backend (RCA, inhibition, action, Telegram) gần như không phải đổi. Công việc chính: **field gateway** (collector + API điều khiển cho thiết bị thật), **firmware**, **hạ tầng MQTT**, vài sửa nhỏ ở topology/readings/field client.

---

## 2. Kiến Trúc Demo Hybrid

Site mô phỏng (Ngã Tư Sở, Cầu Giấy, …) giữ nguyên để demo quy mô. Thêm **site `lab-vdt`** = 1 tủ thật trên bàn demo. Hai collector, hai scrape job, chung toàn bộ backend.

```mermaid
flowchart LR
    subgraph Cabinet["Tủ Lab thật CB-LAB-01 (hộp nhựa)"]
        ESP["ESP32 — bộ giám sát tủ<br/>DHT22, đo điện lưới 12V,<br/>tach quạt, relay 2 kênh"]
        STM["STM32 — bộ điều khiển đèn<br/>TSC-LAB-01 (3 LED + nút lỗi)"]
        CAM1["CAM-LAB-01<br/>Camera Wi-Fi RTSP (Tapo/Imou)"]
        CAM2["CAM-LAB-02<br/>ESP32-CAM (Micro-RTSP)"]
        RT["SW-LAB-01<br/>Router Wi-Fi (chạy bằng powerbank = UPS)"]
        STM -- "UART JSON 1 Hz" --> ESP
    end

    subgraph Laptop["Laptop (Docker Compose)"]
        MQ["Mosquitto :1883<br/>(auth + ACL)"]
        GW["its-field-gateway<br/>metrics :9107 · API :9108<br/>RealDeviceSource"]
        SIM["its-simulator<br/>metrics :9105 · API :9106"]
        PROM["Prometheus"]
        AM["Alertmanager"]
        API["aiops-its-api + workers<br/>inhibition · RCA · actions"]
    end

    TG["Telegram<br/>[Phê duyệt] / [Từ chối]"]

    ESP -- "MQTT outbound<br/>telemetry + LWT" --> MQ
    CAM2 -- "MQTT status" --> MQ
    MQ --> GW
    GW -- "RTSP probe (ffprobe)" --> CAM1 & CAM2
    GW -- "TCP probe" --> RT
    PROM -- "scrape job its-field-lab" --> GW
    PROM -- "scrape job its-devices" --> SIM
    PROM --> AM --> API --> TG
    TG -. "approve" .-> API
    API -. "POST /devices/{id}/actions/{a}<br/>(site lab-vdt → gateway)" .-> GW
    GW -. "MQTT cmd + chờ ack" .-> MQ -.-> ESP
    ESP -. "relay NC: ngắt 5s" .-> CAM1 & CAM2
```

**Quyết định thiết kế**

| # | Quyết định | Lý do |
|---|---|---|
| D1 | **MQTT** cho cả telemetry và lệnh (bỏ Modbus TCP) | ESP32 kết nối **outbound** → đi qua NAT/4G không cần IP tĩnh (bài học Ongrid Frontier). Modbus TCP cần kết nối inbound vào tủ. Một kênh dùng chung cho telemetry + lệnh relay. |
| D2 | Collector thật là **process riêng** (`its-field-gateway`), cùng hợp đồng `DeviceSource`/`FieldMetricsCollector` | Không đụng simulator; scrape job riêng → `ITSCollectorDown` (đã `max by (job)`) báo riêng khi gateway chết. |
| D3 | Gateway expose **cùng API với simulator** (`/healthz`, `/state`, `/devices/{id}/actions/{action}`, `/work-orders`) | `ItsFieldClient` + executor giữ nguyên; chỉ thêm định tuyến theo site. |
| D4 | Topology đánh dấu site `telemetry_source: real`; simulator **bỏ qua** site này, gateway **chỉ xuất** site này | Không trùng series `its_device_info`/`its_device_up` giữa 2 job. |
| D5 | **Không** làm store-and-forward cho metric | Prometheus pull chỉ lấy giá trị hiện tại; dữ liệu đệm không backfill qua scrape được. Mất kết nối được biểu diễn bằng `its_cabinet_telemetry_up=0` (LWT) — đây chính là tín hiệu vận hành cần có. Event log (Loki) có thể mang timestamp cũ → để ngỏ cho sau. |
| D6 | Relay đấu **thường đóng (NC)** | ESP32 khởi động lại / mất điện → camera vẫn có nguồn. Reboot = kích relay 5s. |
| D7 | Credential RTSP/MQTT nằm trong **env/secret**, topology chỉ giữ host/path + tên biến env | `its_topology.yaml` được commit và topology đi vào API, live map, context LLM. |

---

## 3. Phần Cứng — Danh Sách Mua (< 2 triệu)

### 3.1 Đã có sẵn (0 đ)

| Thiết bị | Vai trò trong demo |
|---|---|
| ESP32 DevKit | Bộ giám sát tủ: nhiệt độ, điện lưới, quạt, relay, cầu nối UART↔MQTT cho STM32 |
| STM32F429I-DISC1 (Discovery kit: STM32F429ZIT6, LCD 2,4" cảm ứng, ST-LINK/V2-B onboard) | Bộ điều khiển đèn tín hiệu `TSC-LAB-01` (device type `controller` đã có trong catalog) — LCD hiển thị pha đèn, nút cảm ứng tạo lỗi |
| Laptop | Chạy toàn bộ Docker Compose |
| Điện thoại | Telegram + USB tethering lấy Internet cho laptop (LLM API, Telegram) |
| Máy sấy tóc | Tạo lỗi quá nhiệt |
| Sạc dự phòng (powerbank) 2 cổng USB-A | **"UPS"** của tủ — nuôi router + ESP32 khi mất lưới; không cắm sạc trong lúc demo |
| Router Wi-Fi **mượn** (bạn bè / phòng) | `SW-LAB-01` — "switch" của tủ. Yêu cầu xem §3.5 |

**STM32F429I-DISC1 — cách dùng trong demo**
- **Không cần LED/nút ngoài**: LCD 2,4" vẽ cột đèn giao thông lớn (đỏ/vàng/xanh) + pha hiện tại + bộ đếm `phase_faults`; màn cảm ứng có 2 nút ảo **[Lỗi pha]** và **[Treo]**. Nút B1 (PA0) làm nút dự phòng = [Lỗi pha]. LED LD3 (PG13, xanh) nháy theo nhịp gửi heartbeat, LD4 (PG14, đỏ) sáng khi có lỗi. Khán giả nhìn thấy trạng thái bộ điều khiển ngay trên board.
- **UART tới ESP32**: USART1 PA9/PA10 đã nối ST-LINK VCP (giữ để debug `printf`). Phần lớn chân của DISC1 đã dùng cho LCD (LTDC), SDRAM (FMC), con quay hồi chuyển (SPI5), cảm ứng (I2C3). Ứng viên chân trống: **UART5 — PC12 (TX), PD2 (RX)** trên header. **Bắt buộc kiểm tra trước khi đấu**: STM32CubeMX → Board Selector `STM32F429I-DISC1` → bật UART5 xem có báo xung đột chân không, và đối chiếu schematic trong UM1670.
- **Firmware**: STM32CubeIDE + STM32CubeF4 BSP cho DISC1 (`BSP_LCD_*`, `BSP_TS_*`) — có sẵn ví dụ LCD/touch, không phải viết driver ILI9341.
- **Nguồn**: cổng USB mini-B (ST-LINK) lấy 5V từ LM2596 trên rail "lưới" qua cáp USB mini-B chỉ-nguồn. Dòng ~200–300 mA khi bật LCD. Mất lưới → board tắt, LCD tối → khán giả thấy rõ domino.
- Logic 3,3V nối thẳng ESP32 (TX↔RX chéo, **chung GND**).

### 3.2 Cần mua

Giá tham khảo Shopee / Hshop / ICDayRoi / Thế Giới Di Động (10/2026), dao động ±20%.

| # | Thiết bị | Giá (đ) | Vai trò | Ghi chú chọn mua |
|---|---|---|---|---|
| 1 | Camera Wi-Fi có **RTSP**: TP-Link Tapo C200/C210, hoặc Imou Ranger 2C | 450.000–550.000 | `CAM-LAB-01` — camera "thương mại", luồng H.264 thật | Kiểm tra bật được RTSP (Tapo: tạo "Camera Account"). Ghi lại điện áp adapter (5V hay 9V) để chọn buck. Camera này **không có PoE**; relay đóng vai cổng PoE. |
| 2 | ESP32-CAM (AI-Thinker, OV2640) + đế nạp ESP32-CAM-MB | 130.000–160.000 | `CAM-LAB-02` — camera **lập trình được** để tạo lỗi "treo luồng" | Firmware Micro-RTSP + MQTT; lỗi treo nằm trong RAM → power-cycle chữa được. |
| 3 | Router Wi-Fi — **chỉ mua nếu không mượn được** (TL-WR840N / Tenda N301 / Mercusys MW301R) | 0 (mượn) / 180.000–250.000 | `SW-LAB-01` | Yêu cầu §3.5. |
| 4 | Module relay 2 kênh 5V có opto | 30.000–40.000 | Ngắt nguồn CAM-LAB-01 (CH1), CAM-LAB-02 (CH2) | Đấu tiếp điểm **NC**. Chỉ đóng ngắt DC ≤ 12V. |
| 5 | Cảm biến DHT22 (module) — hoặc DS18B20 chống nước (~30k) nếu cần bớt tiền | 70.000–90.000 | `its_cabinet_temperature_celsius` | DHT22 cho thêm độ ẩm (dùng làm evidence). |
| 6 | Quạt 12V **4 dây** (có chân tach) 80mm + module MOSFET IRF520 | 55.000–85.000 | `its_cabinet_fan_rpm` thật; ESP32 bật quạt khi nóng | Quạt 4 dây/3 dây đều có tach; 2 dây thì không đo RPM. |
| 7 | Adapter 12V 2A + jack DC đực/cái | 60.000–80.000 | **"Điện lưới EVN"** của tủ | Rút adapter = mất điện lưới. |
| 8 | Mạch hạ áp LM2596 ×2 | 30.000–40.000 | 12V → 5V cho ESP32-CAM + STM32; 12V → 5V/9V cho CAM-LAB-01 | Chỉnh áp bằng đồng hồ trước khi nối thiết bị. |
| 9 | Cáp boost USB 5V → 9V/12V (loại "cáp nguồn modem từ sạc dự phòng") | 30.000–50.000 | Router chạy từ powerbank (UPS) | Mua **sau khi** có router: đúng áp + đúng jack ghi trên adapter của router. Router chạy 5V USB thì không cần. |
| 10 | Ổ cắm có công tắc | 40.000–60.000 | Công tắc "mất điện lưới" dễ thao tác trên sân khấu | Thiết bị có chứng nhận, không tự đấu 220V. |
| 11 | Phụ kiện: breadboard, dây Dupont (đực-cái, cái-cái), điện trở 47k + 10k (×4), cáp USB mini-B, cầu chì 2A + đế | 50.000–70.000 | Phân áp đo 12V, cấp nguồn DISC1, bảo vệ rail 12V | LED/nút ngoài không cần — DISC1 có LCD cảm ứng. |
| 12 | Hộp nhựa điện ~ 20×15×10 cm | 40.000–60.000 | "Tủ ITS" — đặt DHT22 + quạt bên trong để demo quá nhiệt thật | Khoét lỗ quạt + lỗ dây. |
| | **Tổng** (router mượn, powerbank có sẵn) | **~995.000 – 1.285.000** | | Nếu phải mua router: +180–250k → ~1,2–1,55 triệu. |

**Ghi chú powerbank**: powerbank **không cắm sạc** trong lúc demo, độc lập hoàn toàn với ổ cắm "điện lưới" → gạt ổ cắm không ảnh hưởng nó, nên loại thường là đủ. Router ~3–5W + ESP32 ~0,5W → 10.000 mAh chạy ~6–8 giờ; sạc đầy trước demo. Nhiều powerbank tự tắt khi tải < 50–100 mA — router cắm chung giữ đủ tải, nhưng vẫn chạy thử 30 phút trước demo.

#### 3.2.1 Thứ tự mua (giảm rủi ro)

| Đợt | Mua | Lý do |
|---|---|---|
| 1 (~600–750k) | Camera RTSP, ESP32-CAM + đế nạp, cáp boost (theo router mượn) | Làm Phase 0: kiểm tra Docker Desktop thấy RTSP trong LAN, ESP32 → MQTT qua router. Rủi ro lớn nhất nằm ở đây. |
| 2 (~550–1.000k) | Relay, DHT22, quạt + MOSFET, adapter 12V, LM2596 ×2, ổ cắm, phụ kiện, hộp | Lắp tủ khi phần mềm gateway đã chạy được. |

#### 3.2.2 Phương án tiết kiệm (~1,0–1,3 triệu) — bỏ router + powerbank

- Mạng: **Windows Mobile Hotspot** của laptop làm "switch" `SW-LAB-01` (đặt băng tần 2,4 GHz; Internet laptop vẫn qua USB tethering điện thoại). Camera, ESP32, ESP32-CAM vào hotspot này (dải `192.168.137.x`).
- UPS: ESP32 cấp nguồn từ **cổng USB của laptop** — laptop có pin nên đúng vai trò UPS.
- Đánh đổi: không có probe switch thật (hotspot luôn "up"); Windows hotspot có thể ngắt khi laptop sleep → tắt sleep, kiểm tra kỹ; kém thuyết phục khi hội đồng hỏi "switch của tủ ở đâu".
- Khuyến nghị: phương án chính nếu ngân sách cho phép; phương án tiết kiệm làm dự phòng khi router hỏng lúc demo.

### 3.3 Sơ đồ nguồn & đấu dây

```
            Ổ cắm có công tắc ("điện lưới")
                     │
              Adapter 12V 2A ─────────────┬───────────────┬──────────────┬──────────────┐
                     │                    │               │              │              │
            Phân áp 47k/10k        LM2596 #1 → 5V   LM2596 #2 → 5V/9V   Quạt 12V      (12V rail)
            → ESP32 GPIO34 (ADC1)    │      │            │            (IRF520 ← GPIO25)
                                     │      └─ DISC1     │
                                     │                   │
                              Relay CH2 (NC)       Relay CH1 (NC)
                                     │                   │
                               ESP32-CAM           Camera Tapo/Imou
                              (CAM-LAB-02)          (CAM-LAB-01)

            Powerbank 10.000 mAh, không cắm sạc ("UPS")
                     ├── USB #1 → ESP32 DevKit (luôn sống khi mất lưới → báo được mất nguồn)
                     └── USB #2 → cáp boost 5V→9V → Router SW-LAB-01 (mạng tủ sống khi mất lưới)
```

| ESP32 pin | Nối tới | Ghi chú |
|---|---|---|
| GPIO34 (ADC1) | Giữa cầu phân áp 47k/10k từ rail 12V | 12V → ~2,1V. Dùng ADC1 vì ADC2 xung đột Wi-Fi. `power_supply_ok = mains_v > 10.5` |
| GPIO4 | DHT22 DATA (+ pull-up 10k) | |
| GPIO35 | Tach quạt (+ pull-up 10k lên 3,3V) | Đếm xung ngắt, 2 xung/vòng |
| GPIO25 | IRF520 SIG | Bật quạt khi > 40°C (firmware) |
| GPIO26 / GPIO27 | Relay IN1 / IN2 | Module relay thường kích mức thấp; chân 26/27 không nháy khi boot |
| GPIO16 (RX2) / GPIO17 (TX2) | DISC1 UART5 TX (PC12) / RX (PD2) — xác nhận bằng CubeMX | 3,3V cả hai bên, nối chéo TX↔RX. **Nối chung GND.** |
| GPIO32 (ADC1) — tuỳ chọn | Phân áp pin 18650 | Chỉ khi dùng UPS 18650 |

**Vì sao thiết kế nguồn như vậy** (sửa lỗi Test 2 của v1): ESP32 và router nằm trên UPS → khi rút adapter 12V, ESP32 **vẫn sống và vẫn có mạng** để báo `power_supply_ok=0`. Camera, ESP32-CAM, STM32 và quạt nằm trên rail lưới → tắt theo, tạo đúng hiệu ứng domino tủ → thiết bị con, đúng với rule `cabinet_power_outage` trong `config/its_inhibition.yaml`.

### 3.4 Mạng

- Router `SW-LAB-01`: SSID riêng (ví dụ `ITS-LAB`), DHCP **đặt IP cố định** (reservation) cho CAM-LAB-01, CAM-LAB-02, ESP32.
- Laptop vào Wi-Fi `ITS-LAB`; Internet cho laptop qua **USB tethering điện thoại** (không phụ thuộc Wi-Fi nơi demo).
- Windows Firewall: mở inbound TCP 1883 (Mosquitto) cho mạng `ITS-LAB`. Docker Desktop: container gateway tới được IP LAN 192.168.x qua NAT — kiểm tra sớm (Phase 0).

### 3.5 Yêu cầu router (mượn hoặc mua)

**Bắt buộc**

| # | Yêu cầu | Vì sao | Cách kiểm tra |
|---|---|---|---|
| R1 | Có Wi-Fi **2,4 GHz** (chuẩn b/g/n) | ESP32, ESP32-CAM chỉ hỗ trợ 2,4 GHz | Router nào cũng có; router 2 băng tần thì giữ băng 2,4 GHz bật |
| R2 | Có **quyền vào trang quản trị** (mật khẩu admin) | Đặt SSID riêng, giữ IP cố định cho thiết bị, tắt AP isolation | Đăng nhập `192.168.0.1` / `192.168.1.1` / `tplinkwifi.net` |
| R3 | **Không bật AP/Client isolation**, **không dùng mạng Khách (Guest)** | Laptop phải gọi được trực tiếp tới camera (RTSP) và ESP32 phải tới Mosquitto trên laptop. Mạng Guest thường chặn thiết bị nói chuyện với nhau | Laptop `ping` được IP ESP32; `ffprobe` tới camera chạy được |
| R4 | Nguồn vào **DC ≤ 12V, công suất ≤ ~8W** (vd 9V 0,6–0,85A, 12V 0,5–0,6A, hoặc 5V USB) | Phải chạy được từ sạc dự phòng (5V 2A = 10W qua cáp boost, hao ~20%) | Đọc nhãn adapter. Router 12V ≥ 1,5A (loại Wi-Fi 6/AX, mesh, modem quang) **không hợp** |
| R5 | Cho mượn được **trọn thời gian dev + demo** và không ai khác phụ thuộc vào nó | Đổi router giữa chừng = đổi IP, đổi cấu hình, phải test lại | Hỏi trước |

**Không cần**: Internet/cổng WAN (Internet laptop đi qua USB tethering điện thoại), Wi-Fi 5 GHz/Wi-Fi 6, cổng LAN.

**Không nên dùng**
- **Router đang phục vụ cả phòng**: lấy đi thì cả phòng mất mạng; để nguyên thì nhiều người dùng chung, nhiễu, và không thể rút nguồn router khi diễn tập mất lưới. Chỉ dùng nếu đó là router phụ không ai dùng.
- **Modem quang GPON nhà mạng (Viettel/FPT/VNPT)**: ăn điện 12V 1A+, khó chạy từ sạc dự phòng; mượn của phòng là cắt Internet của phòng.
- **Router có cổng captive portal / đăng nhập web (mạng trường, công ty)**: ESP32 không đăng nhập được.

**Khi mượn router của bạn**
- Không reset cấu hình gốc nếu chưa hỏi. Chụp màn hình cấu hình cũ trước khi đổi, trả lại đúng như cũ.
- Chỉ cần đổi: tạo/đổi SSID 2,4 GHz (vd `ITS-LAB`), đặt DHCP reservation. Nếu không được sửa DHCP: đặt **IP tĩnh trên thiết bị** (ESP32/ESP32-CAM trong firmware, camera Tapo trong app) ngoài dải DHCP.
- Ghi lại IP gateway của router + cổng web (80/443) → điền `probe_host` / `probe_port` của `SW-LAB-01` (§4.1); dải IP thực tế → sửa `rtsp_host` các camera.

**Phương án thay thế miễn phí khác**: điện thoại Android cũ bật **hotspot** — có sẵn pin (vừa là switch vừa là UPS), 2,4 GHz, đủ 5–10 thiết bị. Nhược điểm: không có cổng web để probe switch (chỉ đo được thiết bị con), hotspot có thể tự tắt khi không ai dùng → tắt "tự tắt hotspot" trong cài đặt.

**Checklist nhận router (15 phút)**
- [ ] Nhãn adapter đạt R4; chạy router bằng sạc dự phòng + cáp boost ≥ 30 phút không tự tắt.
- [ ] Laptop + ESP32 + camera cùng vào `ITS-LAB`, laptop `ping` được ESP32 và camera (R3).
- [ ] `ffprobe` từ container Docker tới camera chạy được (Phase 0).

---

## 4. Hợp Đồng Dữ Liệu

### 4.1 Topology site lab — nguồn sự thật là Inventory DB

Chuẩn production = **`ITS_INVENTORY_BACKEND=db`** (đã là mặc định trong compose): Postgres bảng `its_inventory` có `revision`, sửa qua Web (`features/inventory`) hoặc API có Bearer token, mọi process (API, worker, simulator) đồng bộ theo revision trong ~5–10s. `config/its_topology.yaml` chỉ là **seed** (revision 0) + định dạng import/export.

Cách đưa site lab vào: tạo trên Web (Infrastructure → site/tủ/switch, Devices → thiết bị) **hoặc** `POST /api/v1/its/inventory/import?mode=merge` với đoạn YAML dưới (chạy `dry_run=true` trước). Lưu file YAML này trong repo (`config/inventory/lab-vdt.yaml`) để tái tạo môi trường demo.

```yaml
sites:
  lab-vdt:
    display_name: "Tủ Lab VDT (thiết bị thật)"
    route: "Bàn demo — phần cứng thật"
    telemetry_source: real            # [NEW] simulator bỏ qua, gateway xuất
    geo: {lat: 21.0285, lon: 105.8542}
    uplinks:
      UPL-LAB-01: {kind: internet, provider: viettel, probe_host: "1.1.1.1", probe_port: 53}
    cabinets:
      CB-LAB-01:
        power_feed: LAB-ADAPTER-12V
        ups_capacity_min: 30
        mqtt_node: CB-LAB-01            # topic its/lab-vdt/CB-LAB-01/...
        geo: {lat: 21.02858, lon: 105.85428}
        switches:
          SW-LAB-01:
            uplink: UPL-LAB-01
            probe_host: "192.168.0.1"   # [NEW] cần giữ attributes của switch
            probe_port: 80
            ports: {1: CAM-LAB-01, 2: CAM-LAB-02, 3: TSC-LAB-01}

devices:
  CAM-LAB-01: {type: camera, model: "TP-Link Tapo C200", heading: "Hướng Bắc",
               geo: {lat: 21.02866, lon: 105.85420}, installed_at: "2026-10-10",
               baseline_bitrate_kbps: 1200,
               rtsp_host: "192.168.0.101", rtsp_port: 554, rtsp_path: "/stream2",
               rtsp_credential_env: LAB_CAM01_RTSP,   # "user:pass" trong .env, KHÔNG ở đây
               power_relay: 1}
  CAM-LAB-02: {type: camera, model: "ESP32-CAM OV2640", heading: "Hướng Nam",
               geo: {lat: 21.02850, lon: 105.85436}, installed_at: "2026-10-10",
               baseline_bitrate_kbps: 800,
               rtsp_host: "192.168.0.102", rtsp_port: 8554, rtsp_path: "/mjpeg/1",
               mqtt_node: CAM-LAB-02, power_relay: 2}
  TSC-LAB-01: {type: controller, model: "STM32F103 (mô phỏng TSC)", heading: "Nút giao lab",
               geo: {lat: 21.02862, lon: 105.85432}, installed_at: "2026-10-10",
               mqtt_node: TSC-LAB-01}
```

`baseline_bitrate_kbps` đo thực tế sau khi lắp (Phase 5) rồi cập nhật.

### 4.2 MQTT topics

| Topic | Hướng | QoS / retain | Payload (JSON) |
|---|---|---|---|
| `its/lab-vdt/CB-LAB-01/telemetry` | ESP32 → | 0, 2s/lần | `{"ts":1760000000,"seq":812,"mains_v":12.1,"power_supply_ok":true,"temperature_c":31.4,"humidity_pct":62,"fan_rpm":2140,"ups_battery_ratio":0.93,"relays":{"1":"closed","2":"closed"}}` |
| `its/lab-vdt/TSC-LAB-01/telemetry` | ESP32 (bridge UART) → | 0, 1s/lần | `{"ts":…,"phase":"green","phase_faults":0,"temperature_c":36.0,"uart_age_ms":120}` — ESP32 **ngừng publish** khi UART im > 5s |
| `its/lab-vdt/CAM-LAB-02/telemetry` | ESP32-CAM → | 0, 2s/lần | `{"ts":…,"stream_ok":true,"fps":10,"rssi":-58,"heap_free":81000}` |
| `its/lab-vdt/{node}/status` | node → | 1, **retained**, đặt làm **LWT** | `"online"` khi kết nối, broker tự phát `"offline"` khi node mất |
| `its/lab-vdt/CB-LAB-01/cmd` | gateway → ESP32 | 1 | `{"command_id":"uuid","action":"power_cycle","relay":1,"duration_s":5}` |
| `its/lab-vdt/CB-LAB-01/cmd/ack` | ESP32 → | 1 | `{"command_id":"uuid","status":"done"\|"rejected","detail":"…"}` |
| `lab/lab-vdt/fault` | script demo → | 1 | `{"target":"CAM-LAB-02","fault":"hang"}` — **chỉ dùng cho người dẫn demo**, agent không có quyền topic này (ACL) |

Firmware chỉ chấp nhận `action=power_cycle`, `relay ∈ {1,2}`, `3 ≤ duration_s ≤ 10`; bỏ qua `command_id` đã thấy (idempotent khi QoS1 gửi lặp).

### 4.3 Ánh xạ sang `FieldSnapshot`

| Reading | Nguồn | Quy tắc |
|---|---|---|
| `CabinetReading(CB-LAB-01)` | telemetry tủ | `reachable=False` khi status `offline` hoặc telemetry cũ > 10s; khi đó giữ giá trị cuối nhưng exporter **không** xuất temp/power (tránh báo sai). |
| `DeviceReading(CAM-LAB-01)` | RTSP probe | `up = tcp_ok and rtsp_ok and frames > 0`; `bitrate_kbps`, `fps`, `frame_drop_ratio` từ ffprobe. |
| `DeviceReading(CAM-LAB-02)` | RTSP probe + MQTT | như trên; MQTT `stream_ok` / `rssi` đưa vào event log để RCA phân biệt "host sống, luồng chết". |
| `DeviceReading(TSC-LAB-01)` | MQTT | `up = telemetry mới < 5s`; `metrics = {"phase_faults": …, "temperature_c": …}` (khớp `MetricSpec` của type `controller`). |
| `SwitchReading(SW-LAB-01)` | TCP connect `probe_host:probe_port` | timeout 1s. |
| `UplinkReading(UPL-LAB-01)` | TCP connect `1.1.1.1:53` | timeout 1s. |
| `poe_watts` | relay state | `closed` → watts mặc định của device type, `open` → 0. |

Probe chạy song song (`asyncio.gather`), mỗi probe có timeout riêng; một thiết bị lỗi → `up=False`, **không** làm hỏng cả snapshot (khác `poll() -> None` hiện tại chỉ dùng khi toàn bộ nguồn mất).

---

## 5. Triển Khai Theo Phase

### Phase 0 — Spike rủi ro (0,5 ngày, làm trước khi mua đủ đồ)
- [ ] Mua camera #1 + ESP32-CAM trước. Từ container Docker chạy `ffprobe -rtsp_transport tcp rtsp://…` tới camera → xác nhận Docker Desktop thấy LAN và RTSP chạy.
- [ ] ESP32 có sẵn: publish MQTT tới Mosquitto trên laptop qua Wi-Fi → xác nhận firewall.
- [ ] Đo thời gian 1 lần probe ffprobe (mục tiêu < 4s) để chọn chu kỳ probe.

### Phase 1 — Hợp đồng & topology (1 ngày)

| File | Thay đổi |
|---|---|
| [MODIFY] `its/readings.py` | `CabinetReading.reachable: bool = True` (mặc định giữ tương thích `from_dict`). |
| [MODIFY] `its/collector/exporter.py` | Thêm `its_cabinet_telemetry_up{cabinet_id,site}`; khi `reachable=False` bỏ qua temp/power/fan/battery của tủ đó. Nhận `site_filter` để chỉ xuất `its_device_info` / threshold của site mình sở hữu. |
| [MODIFY] `its/topology.py` | Site giữ `telemetry_source` (mặc định `simulator`, validate ∈ {simulator, real}); switch giữ attributes (`probe_host`, `probe_port`). Helper `sites_by_source(source)`. **Không** thêm các khóa probe vào `PUBLIC_NODE_ATTRIBUTES`. |
| [MODIFY] `its/simulator/engine.py` (hoặc chỗ dựng snapshot) + `simulator/__main__.py` | Bỏ qua site `telemetry_source: real`; exporter của simulator dùng `site_filter`. |
| [MODIFY] `infra/local/prometheus/its_rules.yml` | Rule `ITSCabinetTelemetryLost`: `its_cabinet_telemetry_up == 0` for 30s, severity warning. Thêm test vào `prometheus/tests/its_rules_test.yml`. |
| [MODIFY] `its/inventory/document.py`, `its/inventory/api.py` | Inventory document/API nhận và trả `telemetry_source` của site, attributes của switch (`probe_host`, `probe_port`); validate như parser. Import/export YAML giữ nguyên các khóa này (round-trip test). |
| [MODIFY] `src/web/src/features/inventory/InfraForm.tsx`, `types.ts` | Form site có ô chọn "Nguồn telemetry: Mô phỏng / Thiết bị thật"; form switch có `probe_host`/`probe_port`. Device form đã có `attributes` tự do → nhập `rtsp_host`, `rtsp_path`, `rtsp_credential_env`, `power_relay`, `mqtt_node`. Hiển thị badge "Thiết bị thật" trên Live Map cho site `real`. |
| [MODIFY] `config/actions/targets.yaml` (+ `.example`) | Thêm `lab-vdt` vào `its-field.namespaces` — nếu không, agent **không được** đề xuất reset/reboot ở site này (ranh giới bảo mật có chủ đích, xem `docs/operations/its-inventory.md`). |
| [NEW] `config/inventory/lab-vdt.yaml` | Đoạn YAML §4.1, nạp bằng `POST /api/v1/its/inventory/import?mode=merge`. Seed `config/its_topology.yaml` **không** đổi (giữ demo thuần mô phỏng chạy được khi không có phần cứng). |
| [NEW/MODIFY] tests | `tests/unit/its/test_topology.py` (telemetry_source, switch attrs), `tests/unit/its/test_exporter.py` [NEW] (reachable=False, site_filter), `tests/unit/its/test_simulator.py` (bỏ qua site real). |

### Phase 2 — Field gateway (2–3 ngày)

Package mới `src/backend/aiops_its/its/gateway/`:

| File | Nội dung |
|---|---|
| `mqtt_bridge.py` | `aiomqtt` subscribe `its/{site}/+/telemetry` và `+/status`; cache state theo node kèm thời điểm nhận; `publish_command()` + chờ ack theo `command_id` (timeout 10s). Tự reconnect có backoff. |
| `rtsp_probe.py` | B1: TCP connect host:port (1s). B2: `ffprobe -rtsp_transport tcp -rw_timeout 3000000 -read_intervals %+3 -show_packets -show_streams -of json` → tính `bitrate_kbps` (tổng size gói / 3s), `fps` (số frame / 3s), `frame_drop_ratio = max(0, 1 - frames / (avg_frame_rate × 3))`. Trả `ProbeResult(stage=tcp_refused\|tcp_timeout\|rtsp_error\|no_frames\|ok, …)`. Chạy qua `asyncio.create_subprocess_exec`, giới hạn đồng thời bằng semaphore. |
| `source.py` | `RealDeviceSource(topology, bridge, prober)` hiện thực `DeviceSource.poll()` theo §4.3. Đọc credential từ `os.environ[rtsp_credential_env]`. |
| `app.py` | FastAPI cùng API simulator: `GET /healthz`, `GET /state`, `POST /devices/{id}/actions/{action}` (map `reset_poe_port`/`reboot_device` → `power_cycle` relay `power_relay`; device không có relay → 409), `GET/POST /work-orders` (lưu file JSON đơn giản). Token header giữ `X-Simulator-Token` để `ItsFieldClient` dùng lại (đổi tên sau). |
| `__main__.py` | `python -m aiops_its.its.gateway --metrics-port 9107 --port 9108 --source real --inventory-url http://aiops-its-api:8000`; theo dõi inventory bằng `InventorySync` (chuyển từ `its/simulator/inventory_sync.py` sang `its/inventory/sync.py` để dùng chung) → thêm/sửa thiết bị lab trên Web có hiệu lực trong ~10s, không restart; vòng poll 5s; ghi JSON event ra stdout qua `collector/events.py::diff_snapshots` **kèm `probe_stage`** để Alloy → Loki → RCA trích dẫn. |
| `pyproject.toml` | Thêm `aiomqtt`. Dockerfile backend thêm `ffmpeg`. |

Tests (`tests/unit/its/gateway/` [NEW]): bridge với broker giả (fake client), probe với ffprobe giả (fixture JSON), source ghép snapshot (camera timeout không làm hỏng snapshot, tủ offline → `reachable=False`), app action → publish đúng payload, timeout ack → 504.

### Phase 3 — Định tuyến action theo site (0,5 ngày)

| File | Thay đổi |
|---|---|
| [MODIFY] `platform_kernel/config.py` | `ITS_FIELD_GATEWAY_URL: str = "http://its-field-gateway:9108"`. |
| [MODIFY] `its/field_client.py` | `device_action(device_id, action, *, site_source="simulator")` chọn base URL theo nguồn telemetry của site. |
| [MODIFY] `actions/executors/its.py` | Truyền `telemetry_source` của site của `node` vào client. |
| tests | `tests/unit/actions/test_its_executor.py`: device site real → gọi gateway; site mô phỏng → simulator. |

Kiểm tra thêm: verification `its_device_up` sau action lấy từ Prometheus — với thiết bị thật cần chờ ≥ (thời gian khởi động camera ~30–60s + chu kỳ probe). Tăng cửa sổ verify cho action ITS nếu đang ngắn hơn.

### Phase 4 — Firmware (3–4 ngày, làm song song Phase 2)

Thư mục `firmware/` (PlatformIO, Arduino framework cho ESP32; STM32CubeIDE hoặc PlatformIO cho STM32):

| Project | Việc chính |
|---|---|
| `firmware/esp32-cabinet/` | Wi-Fi + MQTT (PubSubClient) với LWT; đọc DHT22, ADC 12V, tach quạt; điều khiển quạt; relay NC theo lệnh (allowlist §4.2, idempotent); bridge UART STM32 → MQTT; ước lượng `ups_battery_ratio` (đo pin 18650 hoặc đếm thời gian chạy UPS / `ups_capacity_min`); watchdog; `secrets.h` không commit. |
| `firmware/stm32-tsc/` (STM32CubeIDE, DISC1 BSP) | Chu kỳ đèn đỏ/vàng/xanh vẽ trên LCD; gửi JSON 1 Hz qua UART5; nút cảm ứng [Lỗi pha] (hoặc B1) = `phase_faults` 3–6, đèn vàng nháy; nút [Treo] = ngừng gửi UART + LCD đứng hình để tạo `ITSDeviceOffline`; chạm lại để phục hồi. |
| `firmware/esp32cam-rtsp/` | Micro-RTSP (MJPEG) cổng 8554; MQTT status/telemetry; nhận `lab/…/fault {"fault":"hang"}` hoặc nút BOOT → đóng RTSP server nhưng **vẫn giữ Wi-Fi + MQTT** (`stream_ok=false`) → mô phỏng treo firmware; chỉ power-cycle mới hết. |

### Phase 5 — Hạ tầng (0,5 ngày)

| File | Thay đổi |
|---|---|
| [MODIFY] `infra/local/compose.yaml` | Profile `field`: service `mosquitto` (eclipse-mosquitto:2, publish 1883, mount `infra/local/mosquitto/`), service `its-field-gateway` (image backend, command `python -m aiops_its.its.gateway`, publish 9107/9108, label `aiops_its_service: its-collector` để Alloy gom log, `env_file: .env.field`). |
| [NEW] `infra/local/mosquitto/mosquitto.conf`, `acl` | `allow_anonymous false`; user `esp32-cab` chỉ publish `its/lab-vdt/CB-LAB-01/#` + subscribe `.../cmd`; user `gateway` subscribe `its/#`, publish `its/+/+/cmd`; user `lab-demo` publish `lab/#`. File `passwd` sinh bằng `mosquitto_passwd`, **không commit**. |
| [MODIFY] `infra/local/prometheus/prometheus.yml` | Job `its-field-lab` → `its-field-gateway:9107`, scrape 5s. |
| [NEW] `.env.field.example` | `LAB_CAM01_RTSP=user:pass`, `MQTT_USERNAME`, `MQTT_PASSWORD`, `FIELD_GATEWAY_TOKEN`. |
| [NEW] `scripts/lab_fault.py` | CLI dự phòng cho người dẫn demo: `hang CAM-LAB-02`, `recover`. |

### Phase 6 — RCA/Agent cho thiết bị thật (1 ngày)

- `docs/runbooks/rb_its_device_offline.md`: phân nhánh theo `probe_stage` — `tcp_timeout` + tủ có lưới + switch up → khả năng mất nguồn/cáp → **work order**; `rtsp_error/no_frames` + host vẫn trả MQTT/TCP → treo firmware → **đề xuất `its_reset_poe_port`**.
- Kiểm tra log profile `its_device_json` (`config/log_profiles.yaml:76`) parse được trường `probe_stage`, `stream_ok`, `rssi`.
- Test `tests/unit/its/test_its_rca.py`: bundle evidence có `probe_stage=rtsp_error` → action đề xuất là reset PoE, không phải work order.

### Phase 7 — Lắp ráp, hiệu chỉnh, tập dượt (2 ngày)
- Lắp tủ, đo `baseline_bitrate_kbps` thật của 2 camera (trung bình 10 phút) → cập nhật topology.
- Chạy 5 kịch bản §6 mỗi kịch bản 3 lần, ghi thời gian từng chặng vào bảng §7.
- Quay video dự phòng toàn bộ demo.

**Ước lượng tổng**: ~11–13 ngày công cho 1 người; chia 2 người (BE: Phase 1–3, 5–6; nhúng: Phase 4, 7) còn ~1,5 tuần.

---

## 6. Kịch Bản Demo (7 phút)

Màn hình: trái = Live Map (site mô phỏng + site `lab-vdt`), phải = Telegram trên điện thoại (chiếu qua scrcpy). Tủ lab đặt trên bàn, camera quay vào khán giả.

| Phút | Kịch bản | Thao tác | Kết quả mong đợi | Thông điệp |
|---|---|---|---|---|
| 0:00–0:45 | **Mở màn** | Chỉ Live Map: 4 site mô phỏng + tủ lab thật đều xanh | Popup CAM-LAB-01 hiện bitrate/FPS thật, popup CB-LAB-01 hiện nhiệt độ thật | "Cùng một nền tảng cho thiết bị mô phỏng và thiết bị thật — chỉ khác collector." |
| 0:45–2:30 | **S1 — Camera treo luồng → AI đề xuất → kỹ sư duyệt → relay tự sửa** | Bấm nút BOOT trên ESP32-CAM (hoặc `lab_fault.py hang CAM-LAB-02`) | ~45–60s: `ITSCameraOffline` CAM-LAB-02 → RCA: "host còn sống (MQTT online, TCP 8554 refused), tủ có lưới, switch up → treo firmware" → Telegram có nút **[Phê duyệt reset cổng nguồn]**. Bấm duyệt → **relay kêu "tách"**, ESP32-CAM khởi động lại → ~30–60s sau `its_device_up=1` → incident RESOLVED, Telegram báo đã khắc phục. | Human-in-the-loop, hành động có kiểm chứng. |
| 2:30–4:00 | **S2 — Mất điện lưới → 1 thông báo thay vì 4** | Gạt công tắc ổ cắm | Camera ×2, STM32 (đèn tắt), quạt dừng; ESP32 + router vẫn sống trên powerbank. `ITSCabinetPowerFailure` + 3 alert offline → inhibition gom thành **1 incident, 1 tin Telegram** "Tủ CB-LAB-01 mất điện lưới, UPS còn 93%", map vẽ blast radius quanh tủ. Bật lại công tắc → hồi phục. | Topology-aware correlation, chống bão cảnh báo. |
| 4:00–5:00 | **S3 — Quá nhiệt + dự báo** | Hơ máy sấy vào khe tủ (khoảng cách ~20 cm) | Nhiệt độ tăng dần trên map; `ITSCabinetOverheatPredicted` có thể bắn trước, sau đó `ITSCabinetOverheating` (> 55°C); quạt tự bật, RPM tăng thấy trên metric. RCA nhắc quạt đang chạy, độ ẩm, đề xuất work order kiểm tra thông gió. | Predictive + dữ liệu cảm biến thật. |
| 5:00–5:45 | **S4 — Bộ điều khiển đèn lỗi pha** | Chạm nút [Lỗi pha] trên LCD của DISC1 | LCD chuyển vàng nháy, bộ đếm lỗi tăng; `ITSDeviceMetricCritical` `phase_faults` của TSC-LAB-01 → Telegram ưu tiên cao, đề xuất work order (controller **không** cho phép reset PoE theo catalog). | Catalog-driven: thêm loại thiết bị không cần code. |
| 5:45–7:00 | **ChatOps** | Hỏi bot: "Tình trạng tủ lab?", "Tại sao CAM-LAB-02 vừa offline?" | Bot trả lời từ field state + lịch sử incident vừa xảy ra, có trích dẫn evidence. | AI giải thích có căn cứ. |

**Dự phòng**: mỗi kịch bản có bản tương đương trên site mô phỏng (`POST /scenarios/{name}/start` của simulator). Phần cứng trục trặc → chuyển sang site mô phỏng, không dừng demo. Kèm video quay sẵn.

**Kịch bản nên tránh**: "rút cáp mạng camera rồi duyệt reboot" — reboot không chữa được cáp rút, verify sẽ FAILED. Nếu muốn demo rút cáp/rút nguồn đơn lẻ, kết quả đúng là **work order**, không phải reset.

---

## 7. Xác Minh

### 7.1 Tự động
```bash
uv run pytest tests/unit/its tests/unit/actions/test_its_executor.py -q
uv run pytest tests/unit/its/gateway -q
docker run --rm -v "$PWD/infra/local/prometheus:/p" --entrypoint promtool prom/prometheus check rules /p/its_rules.yml
docker run --rm -v "$PWD/infra/local/prometheus:/p" --entrypoint promtool prom/prometheus test rules /p/tests/its_rules_test.yml
```

### 7.2 Thủ công (checklist trước demo)
- [ ] `http://localhost:9107/metrics` có `its_device_up{device_id="CAM-LAB-01"} 1`, `its_cabinet_temperature_celsius{cabinet_id="CB-LAB-01"}` đổi khi chạm tay vào DHT22.
- [ ] `http://localhost:9105/metrics` **không** có series nào của `lab-vdt` (không trùng).
- [ ] `http://localhost:9090/targets`: `its-devices` và `its-field-lab` đều UP.
- [ ] Dừng container gateway → `ITSCollectorDown{job="its-field-lab"}` bắn, site mô phỏng không bị ảnh hưởng.
- [ ] Tắt ESP32 → `ITSCabinetTelemetryLost` (không phải `ITSCabinetPowerFailure`).
- [ ] `mosquitto_pub` không có mật khẩu bị từ chối; user `esp32-cab` không publish được `lab/#`.
- [ ] `grep -r "rtsp://.*:.*@" config/ src/` không ra kết quả.

### 7.3 Ngân sách thời gian (đo ở Phase 7, mục tiêu)

| Chặng | Ước tính |
|---|---|
| Lỗi → probe phát hiện | ≤ 5s (chu kỳ poll) |
| Scrape + rule `for` | 5s + 30s |
| Alertmanager `group_wait` | 10s |
| RCA (LLM) | 20–40s |
| **Lỗi → Telegram** | **~70–90s** |
| Duyệt → relay | ≤ 3s |
| Relay → `its_device_up=1` | 30–60s (thời gian boot camera) |

---

## 8. Rủi Ro

| Rủi ro | Giảm thiểu |
|---|---|
| Docker Desktop (Windows) không thấy camera LAN / ffprobe chậm | Spike Phase 0; phương án B: chạy gateway trực tiếp trên host (`uv run python -m aiops_its.its.gateway`), đổi target Prometheus sang `host.docker.internal:9107`. |
| Wi-Fi nơi demo nhiễu, camera rớt ngẫu nhiên | Router riêng, kênh 2,4 GHz ít nhiễu, đặt sát tủ; Internet qua USB tethering. |
| Camera thương mại cập nhật firmware tắt RTSP | Khóa firmware (tắt auto-update), ESP32-CAM làm camera chính cho S1. |
| Relay/nguồn chập | Chỉ DC ≤ 12V, cầu chì 2A sau adapter, không đấu 220V. Kiểm tra buck bằng đồng hồ trước khi cắm thiết bị. |
| LLM chậm/lỗi lúc demo | Chuẩn bị provider dự phòng trong LiteLLM; thời gian RCA đo trước; có video dự phòng. |
| Lộ credential | `.env.field`, `secrets.h`, `passwd` vào `.gitignore`; topology chỉ có tên biến env. |
| Hai collector xuất trùng site | `site_filter` + test "simulator bỏ qua site real" + checklist 7.2. |

---

## 9. Quyết Định Đã Chốt & Câu Hỏi Mở

**Đã chốt**
- Topology: **Inventory DB** (`ITS_INVENTORY_BACKEND=db`) là nguồn sự thật; YAML chỉ là seed + import/export (file `config/inventory/lab-vdt.yaml` review qua PR rồi import).
- STM32: **STM32F429I-DISC1** — LCD cảm ứng làm mặt bộ điều khiển đèn; UART5 (PC12/PD2, cần xác nhận CubeMX) nối ESP32.
- Mạng + UPS: **router mượn + sạc dự phòng có sẵn** (tổng mua ~1,0–1,3 triệu); router phải đạt yêu cầu §3.5; phương án hotspot laptop §3.2.2 làm dự phòng.

**Còn mở**
1. Vị trí địa lý site lab trên Live Map: nơi bảo vệ thật hay một nút giao Hà Nội giả định?
2. Gap production của inventory (ngoài phạm vi demo): chưa có lịch sử thay đổi theo người sửa (audit), mới chỉ có `revision`. Cân nhắc bảng `its_inventory_history` nếu hội đồng hỏi.
