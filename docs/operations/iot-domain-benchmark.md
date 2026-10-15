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

Suite `iot` có **300 can thiệp khác nhau**, mặc định **mỗi ca một lượt**, tổng
**300 lượt**. Seed gốc giúp tái lập dữ liệu. `--repeats N` là tùy chọn để kiểm tra
độ ổn định; mỗi lần lặp thêm offset `7919 × repeat`, không tạo ca độc lập mới.
Fingerprint kiểm tra can thiệp, không dùng tên ca hoặc seed để tăng số mẫu.

| Độ khó | Số ca | Nội dung |
|---|---:|---|
| Easy | 60 | 20 chu kỳ bình thường, 20 vượt ngưỡng ngắn có nhiễu, 20 mất số đo ngắn không cần incident |
| Medium | 90 | 45 sự kiện môi trường (15 dao động quanh ngưỡng), 30 lỗi metric thiết bị, 15 lỗi phần cứng |
| Hard | 150 | 5 nhóm × 30: số đo giữ nguyên, mất số đo dài kèm lỗi nguồn, drift kèm sự kiện độc lập, upstream kèm cảm biến khác, phục hồi rồi tái phát |

Các ca upstream có mất kênh quan sát 120–240 giây: lỗi vật lý xảy ra đúng lịch,
triệu chứng downstream vẫn đến, metric nguồn bị bỏ khỏi scrape. Không cập nhật
timestamp cho giá trị bình thường đã cache. Ground truth chỉ dùng cho scorer,
không cung cấp cho hệ thống được chấm.

Từ bộ chấm v2, Top-1/Top-3 của mọi suite offline chấm ranking cố định tại
**thông báo đầu của mỗi site + 30 giây**.
Chỉ chấm root đã phát sinh tại thời điểm quyết định; lỗi chưa xảy ra không bị tính
là bỏ sót. Root có lỗi nhưng chưa có quyết định vẫn bị tính là bỏ sót. Điểm sau
hội tụ được báo riêng. Với nhiều root trong cùng site, Top-k là tỷ lệ root có
trong k ứng viên, không phải độ chính xác một nhãn. LLM chỉ gọi một lần mỗi site;
điểm hội tụ LLM là `n/a`, không giả định có phân tích lại.

Localization chỉ chấm node, chưa chấm loại lỗi và lập luận RCA. LLM lấy ứng viên
từ ID rõ ràng trong tiêu đề `root_causes`, không từ node được nhắc trong giải
thích/causal chain; câu trả lời rỗng là bỏ sót, không fallback để tăng điểm.
Evidence/tool topology vẫn thuộc hệ thống được chấm, ghi rõ là hỗ trợ xác định.

Báo cáo v2 có hai bộ detection precision/recall/F1: **phát hiện đúng lỗi** khớp
node/site + lớp alert + metric/meaning nếu khai báo, và **có sự kiện** chỉ kiểm
tra có thông báo. Mỗi root thiếu bằng chứng đúng là FN; thông báo không khớp là
FP, khử trùng theo node/metric. False-positive rate tính trên ca đối chứng.
Không dùng điểm có sự kiện để khẳng định phát hiện đúng lỗi. Các lỗi song
song, nguồn chung và bằng chứng đến muộn tạo thử thách; độ khó khai báo vẫn phải
được đánh giá bằng replay đầy đủ trước khi công bố kết quả nghiên cứu.

```powershell
# Toàn bộ IoT challenge: 300 lượt (offline, không cần Docker)
uv run python scripts/run_its_benchmark.py --suite iot
# Hoặc make benchmark-iot

# Tùy chọn kiểm tra độ ổn định: 300 ca × 2 lượt
uv run python scripts/run_its_benchmark.py --suite iot --repeats 2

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

Các bằng chứng ngày 10/10 chưa chạy đủ 300 ca; không dùng replay 10 ca như kết quả toàn bộ.
Khi kiểm tra lại ở vòng City, Docker hoạt động nhưng chỉ có node Kind; các dịch vụ
ứng dụng, Mongo, Prometheus và simulator không chạy ở các cổng local đã kiểm tra.
Chưa áp dụng script Mongo, chưa xác minh inventory live, pipeline Alertmanager/RCA
live hay phần cứng ngoài hiện trường. MTTR phần cứng và latency/token LLM chưa có
bằng chứng từ các probe này.

## Suite iot2 (AIOpsLab 4 nhiệm vụ)

Suite `iot2` bổ sung Detection → Localization → Analysis → Mitigation bằng
module và CLI riêng. Suite `iot` cũ tiếp tục phục vụ tái lập kết quả lịch sử.
Động cơ thiết kế là báo cáo lịch sử `iot-final-verified` có Top-1 81,2% giống
nhau ở baseline/rule/aiops: cửa sổ `for:` của alert gốc ngắn hơn triệu chứng,
khiến thứ tự fire trùng nhãn; tầng hard chưa có đủ bão cảnh báo để phân hóa.
Con số lịch sử này không phải kết quả đo của `iot2`.

Generator tạo **300 can thiệp khác nhau**, 14 family, seed mặc định `2026`;
mỗi ca một lượt. Quota **75 easy / 105 medium / 120 hard** tương ứng 25/35/40%.
Fingerprint can thiệp và ID ca đều phải duy nhất. Độ khó được khai báo bằng cấu
trúc trước khi chạy; không hiệu chỉnh bằng điểm của aiops hoặc agent.

| Tầng | Family | Số ca | Thử thách |
|---|---|---:|---|
| easy, âm tính | `normal_daynight` | 25 | Dao động chu kỳ |
| easy, âm tính | `near_threshold_blip` | 25 | Chạm ngưỡng ngắn hơn cửa sổ `for:` |
| easy, âm tính | `short_link_blip` | 25 | Treo PoE hoặc mất mẫu 10–25s, tự hồi phục |
| medium | `sensor_slow_drift` | 20 | SensorDrift, cần chuỗi thời gian |
| medium | `stuck_with_moving_neighbours` | 20 | StuckValue trong khi hàng xóm cùng site dao động |
| medium | `rtsp_hang_ping_ok` | 20 | Mất stream, ping còn → reset PoE |
| medium | `hardware_dead` | 15 | Mất cả ping → work order |
| medium | `device_port_flapping` | 15 | PortFlapping → reboot |
| medium | `environment_hazard` | 15 | Hiểm họa đo được, thiết bị vẫn khỏe |
| hard | `cabinet_power_cascade` | 30 | Mất điện tủ; một nửa giấu power monitor 90–180s |
| hard | `uplink_storm` | 30 | 15 failover / 15 work order; một nửa giấu uplink metric 120–240s |
| hard | `switch_down_cascade` | 15 | Switch chết, giấu `its_switch_up` 90–180s |
| hard | `poe_brownout_plus_drift` | 30 | Các port flap đồng bộ, gốc switch im lặng; drift độc lập khác site |
| hard | `switch_plus_independent_sensor` | 15 | Switch chết và sensor kẹt độc lập cùng site, khác nhánh |

Topology benchmark mặc định có **40 site, 40 cabinet, 80 switch**, hai nhánh
switch độc lập tại mỗi site, một thiết bị mỗi loại/site từ catalog City và
**20 site có LTE dự phòng**. LTE nhàn rỗi không có dependency downstream; chỉ
failover chuyển tuyến mới phục hồi kết nối. Đây là cách bố trí cân bằng theo
loại dành riêng cho benchmark: prefix City gốc thiếu sensor và nhánh switch
độc lập để thỏa `_need` và quota. Cấu hình fleet production không bị tái bố trí.
`--sites` thay đổi topology kiểm thử; generator từ chối topology không đủ pool,
không giảm quota hoặc nhân bản can thiệp để đủ 300.

Scorer trong `task_eval.py` dùng các quy tắc sau:

- Detection là quyết định nhị phân theo **ca**: ca dương phát hiện được là TP,
  không phát hiện là FN; ca âm phát hiện là FP, còn lại TN. Precision/recall/F1
  dùng các số này; FPR = FP/(FP+TN) trên đối chứng. Đây khác bộ strict detection
  khớp alert/node/metric của suite `iot` cũ; Gate C chứng minh có tín hiệu sự kiện,
  không chứng minh baseline định vị hay nhận diện đúng từng gốc.
- Ranking là map `site → list`. Top-1/3/5 và MRR chấm từng gốc trong site của nó,
  rồi lấy trung bình trong ca và trung bình các ca. Gốc vắng ranking đóng góp 0;
  hai gốc cùng site không thể đồng thời đứng Top-1. Ca âm không được chấm
  localization/analysis. Symptom masking là tỷ lệ node đang cảnh báo downstream
  của gốc được nhận là triệu chứng, loại chính các gốc khỏi mẫu số; không có
  triệu chứng thì `null`, không coi là 100%.
- Layer/fault accuracy chấm từng gốc: ưu tiên finding đúng node, thiếu thì dùng
  finding đầu trong site; không có finding hoặc sai nhãn đóng góp 0. Reasoning
  dùng judge 1–10 theo sáu tiêu chí; chưa gọi judge thì `null`.
- Mọi TTD/TTL/TTA/TTM tính bằng **giây mô phỏng từ lỗi khởi phát sớm nhất**,
  bao gồm TTM đến `verified_at`; không phải latency của riêng từng giai đoạn.
  Agent bắt đầu cố định tại `T_fault + 60s` để tránh rò nhãn, nên TTD agent và
  streaming system không so trực tiếp. Thời gian chạy máy thật báo riêng.
- Remote mitigation thành công khi hành động hợp lệ và kiểm chứng sau cửa sổ
  120s: mọi thiết bị trong vùng ảnh hưởng có `its_device_up == 1`, không còn
  alert hoạt động trên thiết bị bị ảnh hưởng hoặc gốc. Scorer chấm phục hồi
  quan sát được, không chỉ so tên hành động với nhãn đáp án.
- `create_field_work_order` thành công khi đúng loại và target là node đáp án,
  cabinet của node, hoặc site của node. Phiếu không sửa trạng thái vật lý;
  success của work order phải đọc riêng với `verified_healthy`.
- Side-effect giữ lại cả gián đoạn tạm thời trong cửa sổ kiểm chứng của thiết
  bị khỏe trước can thiệp, ngoài vùng ảnh hưởng. Reboot/reset PoE gây downtime
  60s. Side-effect rate chấm các record đã hành động, gồm cả hành động trên ca
  âm; mitigation success/verified healthy tổng hợp trên ca dương.
- Chỉ record `valid` vào tổng hợp. Báo cáo giữ `n`, CI bootstrap và chênh lệch
  theo cặp trên cùng case ID; record invalid vẫn lưu nguyên nhân trong JSONL.
  Trung bình chi phí/tool calls/turns thuộc từng hệ thống, không cộng các hệ
  thống thành một lần xử lý sự cố.

Năm sai khác có chủ đích so với đặc tả nghiên cứu:

1. Taxonomy thêm `LinkDown` và `EnvironmentalExceedance` cho các tầng có trong
   spec nhưng còn thiếu kiểu lỗi.
2. `predicted_ranking` là map theo site; Top-k/MRR trung bình theo từng gốc trong
   site tương ứng để hỗ trợ đa gốc khác site.
3. Mọi TTx dùng mốc lỗi khởi phát; phiên agent bắt đầu cố định sau 60s, thay vì
   dùng các mốc phát hiện/chẩn đoán khác nhau giữa nhiệm vụ.
4. Work order chấm đúng loại/đối tượng, không giả lập kỹ thuật viên hoặc phục
   hồi vật lý.
5. LLM chạy mẫu phân tầng 4 ca/family vì chi phí: **14 × 4 = 56 ca**, sửa con
   số 64 trong header kế hoạch vốn giả định 16 family. `--per-family` lấy mẫu
   chung; `--agent-per-family` chọn tiếp mẫu LLM trong tập đã chọn.

Tất cả bằng chứng `iot2` là **synthetic replay**. Scripted reference đọc topology
trực tiếp, nên điểm của nó bao gồm hỗ trợ cấu trúc xác định. Ground truth dùng
cho scorer/judge, không đưa cho agent; judge phải khác model agent để giảm
self-preference bias. Chi phí gọi judge chưa cộng vào `est_cost_usd`. Streaming
mitigation dùng playbook tĩnh cho baseline/rule và `LocateItsUpstreamFailureTool`
cho aiops; failover trong benchmark simulator chưa có trong production. Các
kết quả này chưa xác minh phần cứng, telemetry ngoài hiện trường, live E2E hoặc
MTTR của kỹ thuật viên.

Lệnh tái lập, chạy từ repository root:

```powershell
# Pilot chỉ baseline: 14 family × 4 = 56 ca; mặc định worker=1
uv run python scripts/run_iot_task_benchmark.py --per-family 4 --systems baseline_alertmanager --no-scripted --output tmp/iot2-pilot
# Tùy chọn song song offline, cùng seed/topology/quota
uv run python scripts/run_iot_task_benchmark.py --per-family 4 --systems baseline_alertmanager --no-scripted --workers 4 --output tmp/iot2-pilot
# Đầy đủ 300 ca, 3 streaming systems và scripted reference
uv run python scripts/run_iot_task_benchmark.py --output benchmark/results/iot2-full
uv run python scripts/run_iot_task_benchmark.py --workers 8 --output benchmark/results/iot2-full
# LLM/judge chạy tuần tự, model cần cấu hình provider trước khi gọi
uv run python scripts/run_iot_task_benchmark.py --llm-model openrouter/z-ai/glm-5.3-flash --judge-model gemini/gemini-2.5-flash --agent-per-family 4
uv run pytest tests/unit/benchmarks/test_iot2_generator.py -v
uv run pytest tests/unit/benchmarks tests/unit/its -q
```

`--workers` mặc định 1; chỉ song song các hệ thống offline/scripted bằng process
riêng. Không cho `--workers > 1` khi có LLM/judge. Kiểm tra spawn thực xác nhận
kết quả tương đương tuần tự; tùy chọn song song giảm thời gian offline, không
đổi generator, seed, quota hoặc horizon mô phỏng.
Output gồm `results.jsonl`, `summary.json`, `summary.md`; metadata ghi seed/sites/cases/model/workers và
thời gian máy thật. Lệnh mẫu ghi đè output cùng đường dẫn: lưu nguyên báo cáo
pilot ban đầu và dùng đường dẫn mới cho mỗi lần hiệu chỉnh.

Trạng thái nghiệm thu Task 13 ngày 2026-10-14: pilot baseline-only đã hoàn tất
với exit code 0, **56/56 record valid**, 4 worker, **917,461039s (~15,3 phút)**.
Báo cáo gốc giữ tại `tmp/iot2-pilot/summary.md`, `summary.json`, `results.jsonl`.

| Gate | Điều kiện | Kết quả baseline pilot | Kết luận |
|---|---|---|---|
| A | Hard Top-1 ≤60% | 35,0% trên 20 ca hard | Đạt |
| B | Easy FPR >0 | 0,0% trên 12 đối chứng easy | **Không đạt** |
| C | Mỗi family dương tính có detection recall >0 | 11/11 family đạt 100%, mỗi family 4 ca | Đạt |

Recall của 3 family âm tính là `null` theo định nghĩa, không phải 0%. Gate C
chỉ kiểm tra quan sát được ở cấp ca, không đảm bảo đúng nhãn từng gốc.
Không sửa generator sau pilot: easy blip 10–25s/10s cố ý ngắn hơn cửa sổ
`for:` 30s, trong khi các knob được phép hiệu chỉnh là gap/flap của ca hard/
dương tính, không thể làm tăng FPR easy. Kéo dài blip chỉ để qua Gate B sẽ
đổi ý nghĩa đối chứng. Vì vậy Gate B và mục tiêu baseline bị bẫy trên easy
còn mâu thuẫn với thiết kế hiện tại; suite **chưa đạt đủ ba gate nghiên cứu**.

Generator được đóng băng sau pilot baseline, trước khi xem điểm aiops/scripted,
SHA256 `FAD42D9F74931671CDBC05E5197AE3C7A1379E6D1B3230B7AC2ADBF58E52FE19`,
lưu tại `.superpowers/sdd/2026-10-14-iot2-first-ten/frozen-generator.json`.
Smoke trước pilot hoàn tất
14 ca/56 record valid, 3 streaming systems + scripted reference, 8 mục báo cáo,
exit code 0, 1362,858923s (~22,7 phút); chỉ xem tính đầy đủ/cấu trúc, không dùng
điểm hệ thống đề xuất để hiệu chỉnh.

Chạy đủ 300 ca (2026-10-14/15): `--workers 2`, 40 site, 3 streaming systems +
scripted reference, exit code 0, `benchmark/results/iot2-full/`
(run `iot2-20261014T170410Z-459e250a`). Thời gian máy thật **7512,05s (~2h05m)**,
vượt ngưỡng 2 giờ của kế hoạch; chưa giảm `--sites` và chưa chạy lại. Lần thử
đầu với `--workers 8` bị hệ điều hành dừng vì thiếu bộ nhớ, không có kết quả.
Top-1 localization của baseline, rule và aiops cùng 67,8% (n=225); đây là quan sát
sau khi đã đóng băng generator, không dùng để hiệu chỉnh.

Test `uv run pytest tests/unit/benchmarks tests/unit/its -q` sau các tối ưu
snapshot/series: chỉ **1 fail** là `test_smoke_suite_is_fast` (ngưỡng thời gian
23,5s; đo riêng lẻ dao động 20–47s tùy tải máy, một lần pass); không đặt lại
ngưỡng. Tổng số pass/skip chưa được ghi lại nên chưa đưa vào đây.

Changelog hiệu chỉnh: ngày 2026-10-14 giữ nguyên mọi tham số sau pilot baseline
ban đầu; Gate A/C đạt, Gate B không đạt như bảng trên. Topology cân bằng loại
và hai nhánh switch là thích ứng cấu trúc để thỏa yêu cầu generator, không
tune theo điểm hệ thống đề xuất. Không có lần pilot hiệu chỉnh thứ hai.
