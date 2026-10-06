# Kết quả ITS Scientific Benchmark Suite

- Chế độ: `offline` · Bộ ca: `named` · Lặp: 1 · Seed: 2026
- Mô hình LLM: `gemini/gemini-2.5-flash` · Commit: `d3d853b` · Thời điểm (UTC): 2026-10-06T04:19:40+00:00
- Luật chưa mô phỏng offline: không có · Ca sinh bị loại: 0

## 1. So sánh tổng thể

| Chỉ số | baseline_alertmanager | rule_correlation | aiops_its | aiops_its_llm |
|---|---|---|---|---|
| Số ca / số lần chạy hợp lệ | 14 / 14 | 14 / 14 | 14 / 14 | 14 / 14 |
| Tổng số thông báo | 39 | 19 | 15 | 15 |
| Giảm nhiễu cảnh báo | 0.0% (n=14) | 51.3% (n=14) | 61.5% (n=14) | 61.5% (n=14) |
| Top-1 RCA | 91.7% (n=12) | 100.0% (n=12) | 100.0% (n=12) | 100.0% (n=12) |
| Top-3 RCA | 100.0% (n=12) | 100.0% (n=12) | 100.0% (n=12) | 100.0% (n=12) |
| Root recall (gốc được báo) | 100.0% (n=12) | 100.0% (n=12) | 100.0% (n=12) | 100.0% (n=12) |
| Đúng số incident/triệu chứng | 54.5% (n=11) | 100.0% (n=11) | 100.0% (n=11) | 100.0% (n=11) |
| Tỷ lệ chọn sai gốc (thấp tốt) | 0.0% (n=6) | 0.0% (n=6) | 0.0% (n=6) | 0.0% (n=6) |
| MTTD trung bình (s) | 75.4 | 75.4 | 75.4 | 75.4 |
| MTTD p95 (s) | 284.0 | 284.0 | 284.0 | 284.0 |

## 2. Khắc phục, kiểm chứng và chi phí LLM (aiops_its)

| Chỉ số | Giá trị |
|---|---|
| MTTR trung bình / p50 / p95 (s) | 10.0 / 10.0 / 10.0 |
| Tỷ lệ phục hồi thành công | 100.0% (n=2) |
| Độ chính xác kiểm chứng (không báo nhầm 'đã sửa') | 100.0% (n=2) |
| Đề xuất đúng hành động | 100.0% (n=2) |
| Số lần RCA có LLM | 12 |
| Token vào / ra trung bình mỗi RCA | 3554 / 3763 |
| Chi phí trung bình mỗi RCA (USD) | 0.01047 |
| Độ trễ RCA trung bình / p95 (s) | 18.3 / 24.4 |

## 3. Theo nhóm lỗi (Top-1 và số thông báo)

| Nhóm | Số ca | Top-1 baseline_alertmanager | Top-1 rule_correlation | Top-1 aiops_its | Top-1 aiops_its_llm | Thông báo baseline_alertmanager | Thông báo rule_correlation | Thông báo aiops_its | Thông báo aiops_its_llm |
|---|---|---|---|---|---|---|---|---|---|
| device | 3 | 100.0% (n=3) | 100.0% (n=3) | 100.0% (n=3) | 100.0% (n=3) | 3 | 3 | 3 | 3 |
| metric | 3 | 100.0% (n=3) | 100.0% (n=3) | 100.0% (n=3) | 100.0% (n=3) | 3 | 3 | 3 | 3 |
| negative | 1 | n/a | n/a | n/a | n/a | 0 | 0 | 0 | 0 |
| network | 1 | 100.0% (n=1) | 100.0% (n=1) | 100.0% (n=1) | 100.0% (n=1) | 5 | 1 | 1 | 1 |
| platform | 1 | n/a | n/a | n/a | n/a | 1 | 1 | 1 | 1 |
| power | 3 | 100.0% (n=3) | 100.0% (n=3) | 100.0% (n=3) | 100.0% (n=3) | 19 | 5 | 3 | 3 |
| thermal | 1 | 100.0% (n=1) | 100.0% (n=1) | 100.0% (n=1) | 100.0% (n=1) | 3 | 3 | 1 | 1 |
| timing | 1 | 0.0% (n=1) | 100.0% (n=1) | 100.0% (n=1) | 100.0% (n=1) | 5 | 3 | 3 | 3 |

## 4. Theo độ khó

| Độ khó | Số ca | Top-1 baseline_alertmanager | Top-1 rule_correlation | Top-1 aiops_its | Top-1 aiops_its_llm | Thông báo baseline_alertmanager | Thông báo rule_correlation | Thông báo aiops_its | Thông báo aiops_its_llm |
|---|---|---|---|---|---|---|---|---|---|
| easy | 7 | 100.0% (n=6) | 100.0% (n=6) | 100.0% (n=6) | 100.0% (n=6) | 9 | 9 | 7 | 7 |
| hard | 1 | 0.0% (n=1) | 100.0% (n=1) | 100.0% (n=1) | 100.0% (n=1) | 5 | 3 | 3 | 3 |
| medium | 6 | 100.0% (n=5) | 100.0% (n=5) | 100.0% (n=5) | 100.0% (n=5) | 25 | 7 | 5 | 5 |

## 5. Chi tiết từng ca

| Ca | Nhóm | Độ khó | Lần | Thông báo (baseline_alertmanager/rule_correlation/aiops_its/aiops_its_llm) | Top-1 aiops_its | MTTD aiops_its (s) |
|---|---|---|---|---|---|---|
| power_fail | power | medium | 0 | 6/2/1/1 | 100% | 15.0 |
| lens_degrade | device | medium | 0 | 1/1/1/1 | 100% | 575.0 |
| overheat | thermal | easy | 0 | 3/3/1/1 | 100% | 75.0 |
| camera_fail | device | easy | 0 | 1/1/1/1 | 100% | 30.0 |
| uplink_cut | network | medium | 0 | 5/1/1/1 | 100% | 15.0 |
| out_of_order | timing | hard | 0 | 5/3/3/3 | 100% | 30.0 |
| flapping | negative | medium | 0 | 0/0/0/0 | n/a | n/a |
| collector_down | platform | easy | 0 | 1/1/1/1 | n/a | 90.0 |
| vms_pixel_fault | metric | easy | 0 | 1/1/1/1 | 100% | 30.0 |
| road_fog | metric | easy | 0 | 1/1/1/1 | 100% | 30.0 |
| signal_controller_fault | metric | easy | 0 | 1/1/1/1 | 100% | 30.0 |
| cabinet_power_maidich | power | medium | 0 | 7/1/1/1 | 100% | 15.0 |
| ups_drain | power | medium | 0 | 6/2/1/1 | 100% | 15.0 |
| rtsp_hang | device | easy | 0 | 1/1/1/1 | 100% | 30.0 |

## 6. Mô phỏng (twin) và thiết bị thật

Không có cặp thiết bị thật / twin trong lần chạy này.

## 7. Ca không hợp lệ / bỏ qua

Không có.

## Định nghĩa

- **baseline_alertmanager**: mỗi cảnh báo là một thông báo, không tương quan, xếp hạng theo thời điểm báo.
- **rule_correlation**: inhibit_rules tĩnh theo nhãn (`cabinet_id`, `site`) + bảng ưu tiên cố định, không có đồ thị.
- **aiops_its**: TopologyInhibitionPolicy + truy vết thượng nguồn theo topology (xác định, không LLM).
- **aiops_its_llm**: như aiops_its nhưng xếp hạng gốc theo câu trả lời của agent LLM.
- Top-k: nút gốc kỳ vọng nằm trong k ứng viên đầu của site đó (ca nhiều gốc chấm từng gốc).
- Giảm nhiễu: 1 − tổng thông báo của hệ thống / tổng thông báo baseline.
- Tỷ lệ chọn sai gốc: trên ca nhóm `negative` và ca một thiết bị; ứng viên số 1 của một site không phải gốc kỳ vọng, hoặc mở incident khi không được phép.
- MTTD: từ lúc tiêm lỗi tới thông báo đầu tiên. MTTR: từ lúc duyệt hành động tới khi kiểm chứng thành công.
- Lần chạy `invalid` (lỗi hạ tầng) được liệt kê nhưng không tính vào mẫu số.
