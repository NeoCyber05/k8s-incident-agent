# K8s Incident Agent

<p align="center">
<img src="https://img.shields.io/badge/Kubernetes-326CE5?style=for-the-badge&logo=kubernetes&logoColor=white" alt="Kubernetes" />
<img src="https://img.shields.io/badge/Helm-0F1689?style=for-the-badge&logo=helm&logoColor=white" alt="Helm" />
<img src="https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white" alt="Docker" />
<img src="https://img.shields.io/badge/Prometheus-E6522C?style=for-the-badge&logo=prometheus&logoColor=white" alt="Prometheus" />
<img src="https://img.shields.io/badge/Grafana-F46800?style=for-the-badge&logo=grafana&logoColor=white" alt="Grafana" />
<img src="https://img.shields.io/badge/Loki-F2CC0C?style=for-the-badge&logo=grafana&logoColor=black" alt="Loki" />
<img src="https://img.shields.io/badge/Tempo-FF7A00?style=for-the-badge&logo=grafana&logoColor=white" alt="Tempo" />
<br/>
<img src="https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
<img src="https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI" />
<img src="https://img.shields.io/badge/LangGraph-1C3C3C?style=for-the-badge&logo=langgraph&logoColor=white" alt="LangGraph" />
<img src="https://img.shields.io/badge/MongoDB-47A248?style=for-the-badge&logo=mongodb&logoColor=white" alt="MongoDB" />
<img src="https://img.shields.io/badge/React-20232A?style=for-the-badge&logo=react&logoColor=61DAFB" alt="React" />
<img src="https://img.shields.io/badge/TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white" alt="TypeScript" />
<img src="https://img.shields.io/badge/Telegram-26A5E4?style=for-the-badge&logo=telegram&logoColor=white" alt="Telegram" />
</p>

**Nền tảng AIOps cho Kubernetes & Microservices: giám sát hợp nhất, phát hiện sự cố, phân tích nguyên nhân gốc tự động bằng AI Agent và hỗ trợ khắc phục có kiểm soát.**

---

## Tổng quan

K8s Incident Agent gom toàn bộ tín hiệu vận hành của cụm Kubernetes — metrics, logs, traces, trạng thái tài nguyên và runbooks — vào một luồng xử lý thống nhất:

- **Phát hiện**: cảnh báo từ rule engine và thuật toán dự báo được gom nhóm thành sự cố, lưu trữ bền vững.
- **Quan sát**: Web Console hiển thị tổng quan cụm, sơ đồ phụ thuộc dịch vụ, workloads, SLO và dòng thời gian sự kiện.
- **Điều tra**: AI Agent phân tích đa nguồn dữ liệu trên đồ thị phụ thuộc dịch vụ để xác định nguyên nhân gốc, kèm chứng cứ trích dẫn.
- **Khắc phục**: kỹ sư trao đổi với Trợ lý AI qua Web UI hoặc Telegram; mọi hành động thay đổi cụm đều cần phê duyệt trước khi thực thi.

---

## Kiến trúc hệ thống

![Kiến trúc hệ thống](docs/img/architecture.png)

Metrics được thu thập từ cụm Kubernetes và đánh giá qua rule engine kết hợp thuật toán dự báo. Cảnh báo được gom nhóm và lưu thành sự cố. Song song, logs và traces được thu thập liên tục. Khi có sự cố, AIOps Agent kết hợp metrics, traces, logs và runbooks để điều tra, sau đó gửi kết quả tới kỹ sư qua Web UI và Telegram.

---

## Quy trình điều tra của Agent

![Quy trình điều tra của AI Agent](docs/img/agent-workflow.webp)

1. **Sinh giả thuyết ban đầu** — xếp hạng các dịch vụ nghi vấn dựa trên metrics và traces, hợp nhất kết quả để chọn Top-3 ứng viên.
2. **Điều tra có dẫn hướng bằng đồ thị** — các Investigator Agent điều tra song song trên Dependency Graph, truy xuất lặp đồ thị con phụ thuộc, log lỗi đã chắt lọc và tra cứu runbook.
3. **Tổng hợp chẩn đoán & phản hồi sự cố** — Diagnostic Agent tổng hợp kết luận, kiểm chứng chứng cứ qua Citation Gate, rồi xuất xếp hạng nguyên nhân gốc, tóm tắt sự cố và đề xuất hành động khắc phục.

---

<p align="center"><i>A Project for Viettel Digital Talent Program 2026</i></p>
