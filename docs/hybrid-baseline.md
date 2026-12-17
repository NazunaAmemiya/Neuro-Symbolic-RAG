# Baseline Jina + BM25 cho gói thông tư thử nghiệm

Tác vụ thí điểm là tìm tên, mã và phạm vi biểu mẫu đi kèm Thông tư
01/2024/TT-BKHĐT. Tập 10 câu hỏi nháp và đáp án tham chiếu nằm ở
`config/baseline-evaluation.sample.json`; bản local có thể lưu tại
`data/derived/baseline/evaluation.json`. Đây chưa phải bộ kiểm
thử độc lập cho toàn corpus. Audit chunk hiện có `failed_documents: 0` nhưng
`indexing_ready: false`; phép lập chỉ mục này chỉ là thử nghiệm, chưa phải bước
nghiệm thu dữ liệu cho toàn dự án.

Phép thử dùng `corvojaeger/jina-embeddings-v5-text-small` qua Ollama local để
tạo dense vector 1.024 chiều. Prefix `Document:` và `Query:` giữ đúng quy ước
retrieval của adapter từ dự án cũ. `Qdrant/bm25` tạo sparse vector trong Python;
Qdrant lưu cả hai loại và hợp nhất thứ hạng bằng RRF. Vì FastEmbed BM25
không có bộ stem tiếng Việt, phép thử tắt English stemmer và stopword, giữ từ
Unicode gốc. Phép thử dùng cùng sparse vector do Python tạo ra cho cả Qdrant
local mode và Qdrant server.

Mỗi vector nội dung được tạo từ `embedding_view` cùng đường dẫn cấu trúc pháp
lý; một chỉ mục hồ sơ riêng chứa tiêu đề của từng tệp. Payload giữ `chunk_id`,
`document_id`, `source_file`, `package_id`, `parent_document_id`, loại nguồn,
`labels`, `parent_ids`, `owner_node_id` và loại chunk. Ollama nhận
`truncate: false` để báo lỗi nếu input vượt cửa sổ ngữ cảnh thay vì cắt ngầm.
Chunk gốc và offset vẫn lấy từ file local, không biến payload Qdrant thành
nguồn pháp lý có thẩm quyền.

Nguồn Office được đồng bộ từ revision đã khóa ở `config/corpus.lock.json`;
script đồng bộ kiểm tra số file và hash toàn corpus. Sau khi chạy ingest,
review, chunk và audit theo README, khởi động Qdrant riêng của dự án:

```powershell
uv sync --python 3.11 --extra dev --extra baseline
ollama pull corvojaeger/jina-embeddings-v5-text-small
docker compose -f compose.yaml up -d qdrant
.venv\Scripts\python.exe scripts/hybrid_baseline.py index --qdrant-url http://127.0.0.1:6335 --runtime-dir data/runtime/hybrid_baseline_docker
.venv\Scripts\python.exe scripts/hybrid_baseline.py evaluate --runtime-dir data/runtime/hybrid_baseline_docker > data/derived/baseline/hybrid_evaluation.json
.venv\Scripts\python.exe scripts/hybrid_baseline.py ask --runtime-dir data/runtime/hybrid_baseline_docker --question "Hồ sơ mời quan tâm dịch vụ tư vấn qua mạng dùng Mẫu số nào?"
```

Ollama phải đang chạy. Container mới dùng cổng `127.0.0.1:6335`, tách khỏi
stack thực tập cũ. Volume ở `data/runtime/qdrant-server/` được Git ignore;
teammate dựng lại bằng cùng lệnh `index`. Bỏ `--qdrant-url` nếu muốn thử Qdrant
local mode không cần Docker. `index.json` ghi digest mô hình Ollama; lệnh hỏi
dừng nếu mô hình đã đổi sau khi lập chỉ mục. `mixed` mặc định lấy tối đa ba hồ sơ tiêu đề và
bổ sung chunk nội dung; `content` chỉ dùng chỉ mục nội dung. Hai số
`hit_at_k` và `source_hit_at_k` đo khớp chunk và khớp tệp theo nhãn nháp,
`hit_at_1` cho biết căn cứ đúng có đứng đầu hay không. Các chỉ số này không
đo tính đúng đắn pháp lý của câu trả lời.

Lần thử với 10 câu nháp, k=5: `mixed` có đúng chunk ở vị trí đầu 5/10 và
trong top 5 là 10/10; `content` có đúng chunk ở vị trí đầu 1/10 và trong
top 5 là 9/10. Cả hai cùng dùng Jina + BM25. Đây là tập câu hỏi được chọn từ
tiêu đề biểu mẫu trong cùng một gói, nên không đại diện cho truy vấn pháp lý
tự nhiên hoặc corpus đầy đủ. Một phép thử mô hình sinh local trước đó đã
chọn sai Mẫu 8C khi căn cứ Mẫu 3B đứng thứ 5. Bước sinh câu trả lời cần được
đánh giá và kiểm soát riêng; không lấy chỉ số top 5 làm accuracy trả lời.
Khi chạy chỉ mục trên Qdrant Docker, `mixed` đạt 6/10 ở top 1 và 10/10 trong
top 5. Hai runtime có thể khác thứ tự ở các kết quả gần nhau.

Để thử sinh câu trả lời bằng DeepSeek, giữ khóa ngoài repo và chạy:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/run-deepseek-baseline.ps1 `
  -SecretFile 'C:\duong-dan-rieng\deepseek.env' `
  -Question 'Hồ sơ mời quan tâm dịch vụ tư vấn qua mạng dùng Mẫu số nào?'
```

Launcher chỉ nạp khóa vào tiến trình và phục hồi môi trường khi kết thúc.
Teammate dùng file bí mật của riêng họ qua `-SecretFile`; không đưa khóa lên
GitHub. `deepseek-flash` là tên API của dòng DeepSeek V4.1 Flash hiện tại.
Lệnh này gửi câu hỏi và tối đa năm đoạn căn cứ đến DeepSeek; lệnh `ask` mặc
định chỉ liệt kê nguồn ứng viên và không gọi dịch vụ cloud.
Trong một ca thử, `deepseek-flash` chọn đúng Mẫu 3B và dẫn nguồn [5]; đây
chưa phải kết quả đánh giá mô hình sinh trên cả bộ 10 câu.

Nguồn Office vẫn ở Hugging Face. SeaweedFS chỉ thêm khi nhóm cần kho S3
local. SQLite dùng cho lịch sử chat khi có quản lý phiên; Neo4j chờ thiết kế
KG. Compose dự án thực tập cũ không được khởi động bởi lệnh ở đây.
