# Thiết bị IoT và benchmark — 2026-10-10

Inventory demo trong `config/its_topology.yaml` mặc định dùng **City: 7.000 thiết bị
tại 500 điểm ITS**, gồm **5.000 camera và 2.000 thiết bị khác**, với 16 loại.
Benchmark, simulator, Mongo seed và bản đồ ITS cùng materialize inventory này;
số tổng trên bản đồ đọc từ topology, không gán hằng số để làm demo.

| Profile | Camera | Thiết bị khác | Tổng thiết bị | Điểm ITS |
|---|---:|---:|---:|---:|
| Small | 24 | 70 | 94 | 6 |
| City (mặc định) | 5.000 | 2.000 | 7.000 | 500 |
| Stress | 10.000 | 4.000 | 14.000 | 1.000 |

City có 2.500 camera giao thông, 2.000 camera an ninh/giám sát và 500 ANPR;
500 tủ điều khiển đèn, 300 biển VMS, cùng 1.200 bộ đếm/radar/trạm khí tượng và
cảm biến. Cấu hình seed gọn có chỉ thị `fleet: {profile: city}`; cùng một hàm
`expand_fleet` sinh ID, tọa độ và kết nối xác định khi load YAML hoặc seed Mongo.
Giữ nguyên 94 thiết bị và 6 site ban đầu; thêm thiết bị tại các điểm mới thay vì
nhồi vào switch cũ. Stress giữ toàn bộ City làm phần đầu và thêm thiết bị/site.
Đây là quy mô mô phỏng, không phải thống kê thiết bị đã lắp ngoài hiện trường.
Tọa độ các điểm mới là vị trí tổng hợp quanh Hà Nội và được ghi rõ là mô phỏng.

Các nhóm yêu cầu gồm camera giao thông, camera an ninh/giám sát, tủ điều khiển đèn
giao thông, biển VMS, cảm biến nhiệt độ/độ ẩm, mực nước, dòng chảy và tốc độ/hướng
gió. Có thêm lượng mưa, tầm nhìn, chất lượng không khí và ánh sáng. Giữ camera
ANPR, bộ đếm giao thông, radar tốc độ và trạm khí tượng đã có.

## Cơ sở và giả định

Camera giám sát có luồng video và chẩn đoán dịch vụ; tham khảo
[ONVIF Profile T](https://www.onvif.org/profiles/profile-t/). Tủ điều khiển và biển
VMS là hai loại thiết bị khác nhau; [danh mục NTCIP](https://www.ntcip.org/document-numbers-and-status/)
tách NTCIP 1202 cho bộ điều khiển đèn và 1203 cho biển thông tin điện tử.
Catalog này chưa triển khai hay chứng nhận driver ONVIF/NTCIP.

Mô phỏng lưu lượng dùng Q = vận tốc trung bình × tiết diện, theo
[phương pháp velocity-area của USGS](https://www.usgs.gov/water-science-school/science/how-streamflow-measured).
Mỗi cảm biến dòng chảy demo khai báo `cross_section_area_m2: 2.5`; đây là tiết diện
cố định của mô hình demo. Thiết bị thực cần hiệu chuẩn tiết diện/rating theo vị
trí và mực nước, không sử dụng 2.5 như hằng số phổ quát.

Ngưỡng nhiệt độ, mưa, gió, bụi, nước là cấu hình minh họa theo site, chưa phải
ngưỡng vận hành hoặc tiêu chuẩn pháp lý được chứng nhận. Các model mới được ghi
rõ là thiết bị mô phỏng theo nhóm chức năng. Cảm biến nối qua field gateway là
đại diện logic ở lớp inventory; chưa mô phỏng riêng từng bus RS485/LoRa.

Bộ đếm giao thông cho phép 0 xe/phút; lưu lượng âm là số đo không hợp lệ.
Độ chiếm làn cao là sự kiện giao thông, không phải cảm biến hỏng. Độ sáng VMS
được hiểu tương đối với mức yêu cầu, để việc giảm sáng ban đêm không tự thành lỗi.

`meaning: environment` chỉ sự kiện môi trường; nước cao không làm cảm biến thành
thiết bị hỏng. `meaning: device_health` dùng cho lỗi thiết bị, dữ liệu cũ, sai lệch
so với tham chiếu. Thiếu metric đã khai báo là `unknown`, không tự điền 0 hoặc
chấm sức khỏe 100. Sai lệch chỉ có căn cứ khi có phép đo tham chiếu độc lập;
tham chiếu trong replay được mô phỏng, chưa được đo ngoài hiện trường.

Tủ điều khiển, VMS và cảm biến DC không được phục hồi bằng reset PoE. Quyền hành
động đọc từ catalog; cảm biến không hỗ trợ hành động từ xa được đề xuất kiểm tra
hiện trường. Khả năng reboot của từng model thực phải được cấu hình khi onboarding.

## Quy mô và độ khó

`infra/aiopslab/` trong checkout này chứa 7 YAML quan sát. Registry thực nằm tại
`AIOpsLab/aiopslab/orchestrator/problems/registry.py`: **89 task được đăng ký**.
Task AIOpsLab gồm các bài detection/localization/analysis/mitigation nên không
đồng nhất với số fault hoặc số kịch bản IoT độc lập. Con số registry không chứng
minh tất cả task đang chạy được.

Suite `iot` có **300 can thiệp khác nhau**, mặc định **5 seed offsets**
`7, 23, 101, 2026, 7919`, tức **1.500 lượt**. Seed dùng để lặp lại cùng kịch bản
dưới nhiễu khác nhau, không tính thành 1.500 kịch bản độc lập. Fingerprint kiểm
tra can thiệp, không dùng tên ca hoặc seed để tăng số mẫu.

| Độ khó | Số ca | Nội dung |
|---|---:|---|
| Easy | 60 | 40 chu kỳ bình thường, 20 mất số đo ngắn không cần incident |
| Medium | 90 | 45 sự kiện môi trường, 30 lỗi metric thiết bị, 15 lỗi phần cứng |
| Hard | 150 | 5 nhóm × 30: số đo giữ nguyên, mất số đo dài kèm lỗi nguồn, drift kèm sự kiện độc lập, upstream kèm cảm biến khác, phục hồi rồi tái phát |

Các ca upstream có mất kênh quan sát 120–240 giây: lỗi vật lý xảy ra đúng lịch,
triệu chứng downstream vẫn đến, metric nguồn bị bỏ khỏi scrape. Không cập nhật
timestamp cho giá trị bình thường đã cache. Ground truth chỉ dùng cho scorer,
không cung cấp cho hệ thống được chấm.

Top-1/Top-3 của IoT chấm ranking cố định tại **thông báo đầu của mỗi site + 30 giây**.
Chỉ chấm root đã phát sinh tại thời điểm quyết định; lỗi chưa xảy ra không bị tính
là bỏ sót. Root có lỗi nhưng chưa có quyết định vẫn bị tính là bỏ sót. Điểm sau
hội tụ được báo riêng. Với nhiều root trong cùng site, Top-k là tỷ lệ root có
trong k ứng viên, không phải độ chính xác một nhãn. LLM chỉ gọi một lần mỗi site;
điểm hội tụ LLM là `n/a`, không giả định có phân tích lại.

Báo cáo có detection precision/recall/F1, false-positive rate và phân nhóm quan
sát. Phát hiện sự kiện và định vị nguyên nhân là hai chỉ số riêng. Các lỗi song
song, nguồn chung và bằng chứng đến muộn tạo thử thách; độ khó khai báo vẫn phải
được đánh giá bằng replay đầy đủ trước khi công bố kết quả nghiên cứu.

```powershell
# Toàn bộ IoT challenge: 300 × 5 (offline, không cần Docker)
uv run python scripts/run_its_benchmark.py --suite iot
# Hoặc make benchmark-iot

# Một seed: 300 lượt, không phải kết quả mặc định 5 seed
uv run python scripts/run_its_benchmark.py --suite iot --repeats 1

# Một nhóm để kiểm tra nhanh
uv run python scripts/run_its_benchmark.py --suite iot --scenarios iot/upstream_plus_independent_sensor --repeats 1

# Giữ cùng challenge, đổi quy mô fleet một cách rõ ràng
uv run python scripts/run_its_benchmark.py --suite iot --fleet-profile small
uv run python scripts/run_its_benchmark.py --suite iot --fleet-profile stress

# Probe inventory -> simulator -> exporter -> truy vấn, không chạy toàn benchmark
uv run python scripts/verify_iot_fleet.py --profile city
```

Suite `full` hiện hữu giữ các named/generated/twin case; số mẫu mỗi template tăng
từ 8 lên 24. Suite `iot` là challenge riêng và hiện chỉ cho phép offline.

## Inventory đã lưu trong MongoDB

Sửa seed YAML không ghi đè inventory đã lưu. Script dưới đây mặc định chỉ xem
trước. Khi MongoDB hoạt động, `--apply` cập nhật bằng transaction có kiểm tra
revision, không reset inventory, không di chuyển thiết bị cũ, bỏ qua site `real`.
Các site mô phỏng mới chỉ được thêm khi mọi ID site/uplink/tủ/switch/thiết bị
đều không va chạm inventory hiện có. Site đã tồn tại không bị tái sinh thiết bị
đã xóa hoặc thay thế chỉnh sửa. Đọc inventory đã lưu không tự mở rộng từ seed.
Catalog đã tùy chỉnh được giữ lại; có thể cần sửa từng loại qua giao diện nếu
muốn áp dụng ngữ nghĩa mới cho cấu hình tùy chỉnh.

```powershell
uv run python scripts/update_iot_inventory.py
uv run python scripts/update_iot_inventory.py --fleet-profile city --apply
# Nâng City lên Stress vẫn giữ ID và kết nối của City
uv run python scripts/update_iot_inventory.py --fleet-profile stress --apply
```

Baseline mặc định là `HEAD:config/its_topology.yaml` trước thay đổi này. Sau khi
commit seed mới, muốn so sánh catalog cũ cần truyền bản seed cũ đã lưu bằng
`--previous-seed <duong-dan-yaml>`. Script giữ nguyên sửa đổi của người dùng nếu
không khớp baseline, không tự ép ngưỡng mới.

## Bản đồ và giới hạn tài nguyên

Số camera, thiết bị khác và tổng thiết bị trên bản đồ được tính từ toàn inventory.
Lọc lớp/trạng thái áp dụng lên thành viên nhóm và số hiển thị; thống kê fleet
vẫn phản ánh toàn bộ inventory. Gom cụm và culling theo viewport chỉ giảm phần
phải vẽ, không xóa thiết bị khỏi dữ liệu. Có thể tìm toàn bộ thiết bị và xem từng
thành viên cụm, kể cả ở mức zoom tối đa. Sidebar hiển thị 50 kết quả đầu và có
`Xem thêm` để duyệt tất cả; không cắt số thiết bị trong inventory.
Ở mức tổng quan thành phố, các điểm ITS tiếp tục được gom theo không gian.
Popup giữ toàn bộ thành viên để chọn từng điểm. Danh sách dự báo và kết nối
mạng hiển thị 50 mục mỗi lần; phần kết nối không mount khi đang đóng.
Sau 30 giây không có snapshot mới, sức khỏe chuyển sang `unknown`, bỏ điểm
sức khỏe và dự báo cũ; inventory vẫn hiển thị đầy đủ.

Luồng live và trend không còn cắt 2.000 series. Mỗi vector có giới hạn 250.000
series; vượt giới hạn làm truy vấn thất bại rõ ràng thay vì trả fleet thiếu.
Giữ timestamp của các thiết bị ở cuối vector; dữ liệu thiếu vẫn là `unknown`.
Benchmark offline cũng trả `timestamp(selector)` theo thời điểm scrape, cùng
bộ lọc metric/site; điều này không thay thế phép đo timestamp ngoài hiện trường.

## Bằng chứng kiểm tra City/Stress

- City probe qua simulator/exporter/query: đủ 7.000 trạng thái thiết bị và
  measurement identity; 76.964 series xuất ra. Probe cuối tải topology 0,271 giây;
  snapshot, export, ingest và truy vấn 1,802 giây trên máy kiểm tra.
- Stress probe: đủ 14.000 thiết bị/10.000 camera, 153.914 series; tải topology
  0,551 giây, chuỗi snapshot/export/ingest/query 4,102 giây. Đây là một snapshot,
  chưa đo throughput nhiều giờ hoặc đồng thời với stack live.
- Cả hai profile sinh đủ 300 can thiệp khác nhau: 60 easy, 90 medium, 150 hard.
- Backend fleet/migration/profile kiểm tra cuối: 74 passed; sửa sau review về
  nâng City lên Stress và metadata hardware: 64 passed, rồi 5 CLI tests passed.
- Telemetry, health, RCA và agent tools: 125 passed; series timestamp và live
  acquisition: 33 passed. Mongo live tests bị skip khi server không hoạt động.
- Kiểm tra backend tích hợp cuối: **276 passed, 1 skipped**, 230,36 giây;
  log `benchmark/results/iot-city-verified/backend-tests.log`.
- Frontend cuối: **47 file / 340 tests passed**, typecheck và production build
  passed. Review cuối không còn P1/P2 trong phạm vi bản đồ.
- Browser production preview hiển thị đúng 5.000/2.000/7.000. Tổng quan có
  **36 cụm + 4 điểm riêng**, đại diện đủ **500 điểm / 7.000 thiết bị**; popup
  cụm mở được danh sách thành viên. Tìm/chọn `SIM-WIND_SENSOR-00100`, mở popup
  và tải kết quả tìm kiếm từ 50 lên 100. Sau lỗi poll và tiến đồng hồ replay
  31 giây, đủ 7.000 thiết bị chuyển sang chưa rõ, popup bỏ điểm sức khỏe cũ.
  Không có JavaScript page error. Browser dùng JSON sinh từ probe offline và
  đồng hồ replay bắt đầu tại timestamp snapshot gốc, không phải backend live.
- Artifact: `benchmark/results/iot-city-verified/city-verification.json`,
  `stress-verification.json`, `city-browser-verification.json` và ảnh bản đồ.
- Pilot City thực hiện một ca hard `iot/upstream_plus_independent_sensor/000`,
  một repeat, trên 7.000 thiết bị. Cả ba hệ thống có Top-1 quyết định đầu 50%;
  rule correlation và aiops_its đạt 100% sau hội tụ. Số thông báo giảm từ 18
  xuống 4 (77,8%). Đây là replay tổng hợp, không dùng LLM và không chứng minh
  kết quả toàn challenge. Báo cáo:
  `benchmark/results/iot-city-pilot/its-20261010T090937Z/summary.md`.

## Bằng chứng trước mở rộng fleet

- Backend tập trung: 264 passed, 1 skipped; test Mongo live bị skip khi không có MongoDB.
- Kiểm tra cuối sau sửa ngữ nghĩa lưu lượng/VMS: 167 passed, 1 skipped cho benchmark, metric, health và nâng cấp seed.
- Kiểm tra bổ sung sau review: 22 passed cho IoT, LLM và xuất báo cáo; 25 passed cho RCA/template thông báo.
- Correlation API và giao diện Telegram ITS: 37 passed sau cập nhật topology.
- Frontend: 46 file, 323 test passed; typecheck và production build passed.
  Để build chạy được, sửa tối thiểu 4 lỗi TypeScript trong CloudTopology hiện
  hữu: 3 import không dùng và callback cleanup test trả về sai kiểu.
- Bộ test toàn repo đã chạy nhưng còn lỗi ngoài phạm vi và lỗi quyền thư mục tạm;
  log `benchmark/iot-pytest-full.log` ghi 55 test failed tại thời điểm chạy. Các
  assertion topology cũ liên quan thay đổi này được sửa và kiểm tra lại riêng.
- Replay thực hiện **10 ca, mỗi nhóm một ca, một repeat**, không có ca invalid.
  Báo cáo: `benchmark/results/iot-final-verified/its-20261010T081317Z/summary.md`.

Chưa chạy đủ 300 ca hoặc 1.500 lượt; không dùng replay 10 ca như kết quả toàn bộ.
Khi kiểm tra lại ở vòng City, Docker hoạt động nhưng chỉ có node Kind; các dịch vụ
ứng dụng, Mongo, Prometheus và simulator không chạy ở các cổng local đã kiểm tra.
Chưa áp dụng script Mongo, chưa xác minh inventory live, pipeline Alertmanager/RCA
live hay phần cứng ngoài hiện trường. MTTR phần cứng và latency/token LLM chưa có
bằng chứng từ các probe này.
