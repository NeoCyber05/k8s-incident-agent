# Quản lý kết nối và model AI

Trang **Hệ thống → Provider** quản lý API key và model cho Trợ lý AI, RCA và agent. Mở trang để thêm hoặc sửa provider trực tiếp; không cần token quản trị Integrations. Đường dẫn `/integrations` cũ chuyển tới trang Provider.

## Thêm provider

Tạo một profile riêng cho mỗi credential. Gemini dùng API key của Google; Custom Gateway cần Base URL và API key của gateway. OpenRouter dùng key từ trang `https://openrouter.ai/settings/keys`, tự điền endpoint `https://openrouter.ai/api/v1`; model ID giữ nguyên dạng `vendor/model`. Mỗi profile giữ key riêng, được mã hóa ở backend. Khi sửa profile, để trống ô key để giữ key cũ; bật tùy chọn xóa key nếu muốn gỡ key. Loại provider không đổi sau khi tạo, nên hãy tạo profile mới nếu đổi provider.

Nhập model mặc định hoặc lấy danh sách model sau khi cấp key. Có thể tìm theo tên, vendor hoặc model ID. OpenRouter lấy catalog từ `/models` và chỉ hiển thị model có đầu ra văn bản; catalog không chứng minh key có quyền hay đủ số dư gọi từng model. **Kiểm tra kết nối** gửi một yêu cầu nhỏ tới provider. Việc lưu hoặc kiểm tra profile không tự đổi model mặc định hay model của chat/RCA. Timeout và endpoint OpenRouter/LiteLLM nằm trong **Nâng cao**.

Trạng thái **Kết nối thành công** hoặc **Kiểm tra thất bại** chỉ áp dụng cho revision và model đã kiểm tra. Sau khi lưu thay đổi, cần kiểm tra lại. **Chưa lưu** đánh dấu cấu hình đang chỉnh sửa, chưa áp dụng cho các lượt chạy.

Profile đang được dùng bởi binding hoặc chat không thể tắt. Hãy chuyển binding và lựa chọn riêng trong các chat sang profile khác trước. Lỗi `CONNECTION_IN_USE` cho biết profile còn được tham chiếu. Nếu hai tab cùng sửa một profile, lỗi `CONFIG_CONFLICT` nghĩa là revision đã đổi; tải lại cấu hình rồi áp dụng thay đổi trên revision mới.

## Chọn model theo phạm vi

Trong **Model theo chức năng**, chọn binding mặc định hoặc gán profile/model riêng cho Trợ lý AI, RCA hay agent. Lựa chọn rỗng kế thừa từ cấu hình mặc định; mặc định rỗng tiếp tục dùng cấu hình legacy hoặc biến môi trường. Các binding áp dụng cho lượt chạy mới.

Trong Trợ lý AI, bộ chọn ở chân khung nhập chỉ lưu lựa chọn vào cuộc chat hiện tại. Model này có hiệu lực với các lượt gửi tiếp theo trong chat đó và không đổi chat khác, binding hệ thống hay RCA. Lựa chọn được lưu trên session nên các kênh tiếp tục cùng session cũng dùng chung cấu hình đó.

RCA có binding riêng. Investigator và remediation được gọi bên trong một lượt RCA kế thừa model đã chốt cho lượt RCA đó. Binding **Agent** dành cho consumer độc lập; trang sẽ ghi rõ khi chưa có consumer như vậy được đăng ký.

## Đọc trạng thái thực thi

Thông tin binding là cấu hình cho lượt chạy sau. Lịch sử chạy dùng snapshot được lưu tại thời điểm resolve:

- **Chưa gọi model**: cấu hình đã resolve nhưng lượt chạy không gửi request tới provider.
- **Đã gửi yêu cầu**: provider đã nhận request nhưng chưa có phản hồi hoàn tất hoặc request thất bại.
- **Đã phản hồi**: provider trả về response. Nếu provider báo model khác, giao diện hiển thị riêng model response; model ID đã chọn vẫn được giữ như requested model.
- Lượt chạy legacy không có snapshot sẽ hiện **Chưa có thông tin model**. Không suy diễn provider từ chuỗi model cũ.

API key, Base URL và nội dung credential không nằm trong snapshot thực thi. API Provider dùng cùng cách truy cập với các API workspace, không có bước xác thực token Integrations riêng.

## Triển khai schema

Với MongoDB, cập nhật validator `llm_connections` để chấp nhận `openrouter` trước khi tạo profile. Quy trình bootstrap hiện có (`uv run python -m aiops_its.mongo_bootstrap`) đồng bộ validator và giữ dữ liệu hiện tại; thực hiện trong bước triển khai backend. Các kiểm thử dùng database riêng, không cập nhật schema database vận hành.

Migration `023_ai_connections` là additive và giữ nguyên ciphertext của cấu hình legacy khi tạo profile chuyển tiếp. Áp dụng migration trước khi chạy phiên bản backend có routes mới, sau đó triển khai frontend. Giữ dữ liệu legacy khi cần rollback ứng dụng cũ; không downgrade production để xóa lịch sử snapshot. Thay đổi schema trên môi trường thật vẫn cần theo quy trình triển khai của môi trường đó.

Các bài kiểm tra lưu cấu hình và binding dùng database MongoDB riêng; các request provider được mô phỏng. Chúng không chứng minh key hiện tại có quyền gọi model, gateway đang reachable, hay provider thật trả về model nào.
