# Baseline Jina + BM25

Tài liệu này giải thích cách tạo embedding và đánh giá truy xuất. Xem
[README](../README.md#dựng-dữ-liệu-và-qdrant-từ-bản-clone-mới) để dựng nguồn,
Markdown, registry hiệu lực và chunks trước. Baseline không dùng KG. Audit chunk
đã có `failed_documents: 0`; `indexing_ready: false` cho biết nhóm chưa hoàn
thành các gate nghiệm thu dữ liệu, không ngăn chạy baseline thử nghiệm.

## Chạy index toàn corpus từ chunks đã chuẩn bị

Mở Docker Desktop và Ollama, sau đó chạy tại thư mục gốc repo:

```powershell
uv sync --python 3.11 --extra dev --extra baseline
ollama pull corvojaeger/jina-embeddings-v5-text-small
docker compose -f compose.yaml up -d qdrant
.venv\Scripts\python.exe scripts/audit_embedding_inputs.py
.venv\Scripts\python.exe scripts/hybrid_baseline.py index --all-packages `
  --qdrant-url http://127.0.0.1:6335 `
  --runtime-dir data/runtime/full_corpus
.venv\Scripts\python.exe scripts/audit_vector_index.py `
  --runtime-dir data/runtime/full_corpus
```

`ollama pull` chỉ tải model. Lệnh `index` đọc các `embedding_views` từ chunks,
gửi theo batch sang Ollama, nhận dense vector, tạo sparse BM25 và ghi cả hai
vào Qdrant. Lệnh audit cuối đối chiếu số vector thực tế với đầu vào. Index
đã dựng trên máy nhóm có 32.375 vector nội dung và 211 vector hồ sơ.

```powershell
.venv\Scripts\python.exe scripts/hybrid_baseline.py ask `
  --runtime-dir data/runtime/full_corpus `
  --question 'Theo Thông tư 134/2026/TT-BTC, Mẫu số 1A dùng để lập hồ sơ gì?'
.venv\Scripts\python.exe scripts/hybrid_baseline.py evaluate `
  --runtime-dir data/runtime/full_corpus `
  --evaluation config/baseline-evaluation.easy.draft.json
```

30 câu Easy trong file mới có đáp án và chunk tham chiếu để nhóm rà soát.
Lệnh `evaluate` đo `hit_at_1`, `hit_at_k` của chunk và
source; nó chưa chấm câu trả lời sinh bởi LLM. Script vẫn mặc định dùng file
10 câu `config/baseline-evaluation.sample.json` nếu bỏ tham số `--evaluation`.

Khi câu hỏi nêu một số văn bản có trong corpus, lệnh hỏi tự giới hạn vào
gói đó. Câu hỏi nêu "theo Điều" ưu tiên văn bản chính; số mẫu duy nhất chọn
file mẫu tương ứng; "tệp bảng biểu" cùng số Biểu chọn workbook và sheet khi
xác định được. Câu hỏi không rõ hoặc nhắc nhiều văn bản vẫn tìm rộng.
Nếu số văn bản được nêu không có trong snapshot, hệ thống trả "văn bản chưa có
trong corpus". Dùng `--no-auto-route` để so với truy xuất toàn corpus;
`--package-filter` và `--source-file-filter` dành cho thử nghiệm một nguồn cụ thể.

Với câu hỏi về bảng trong một file biểu mẫu đã chọn rõ, hệ thống đọc cấu trúc
hàng/cột của **toàn bộ file** để tìm bảng có cả nhãn hàng và tiêu đề cột được
hỏi. Nó chỉ đưa bảng lên đầu khi có một bảng khớp rõ nhất; nếu nhiều bảng
cùng khớp hoặc không đủ thông tin, thứ hạng Qdrant được giữ nguyên. Bước này
hiện áp dụng cho bảng Word có cấu trúc ô; workbook Excel cần cơ chế nhận diện
vùng bảng và header riêng. Đây là bước chọn căn cứ, chưa tự trả lời giá trị ô.

## Dữ liệu được lưu ở đâu, chạy lại thế nào?

- `data/runtime/qdrant-server/`: volume Qdrant chứa vector; Docker Compose dùng
  `127.0.0.1:6335`. Đóng/mở container không cần embedding lại.
- `data/runtime/full_corpus/index.json`: tên hai collection, digest model và
  hash manifest chunks. Lệnh `ask` dùng file này để chọn index đúng.
- Cả hai thư mục đều được Git ignore. Bản clone mới không tự có vector;
  teammate phải chạy `index` sau khi tái tạo chunks. Không có bước tải vector
  từ GitHub hoặc Hugging Face.
- Nếu index bị gián đoạn, chạy lại đúng lệnh `index` với cùng `runtime-dir`.
  Indexer so hash đầu vào và dùng lại các vector đã ghi; chỉ sinh phần thiếu.
  Nếu model hoặc snapshot thay đổi, không trộn vector của hai phiên bản.
- Nếu cần index không dùng Docker, bỏ `--qdrant-url` và dùng runtime khác;
  đó là Qdrant local mode, không phải container ở trên.

## Cấu trúc embedding và retrieval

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
script đồng bộ kiểm tra số file và hash toàn corpus. Các lệnh sau chỉ đánh giá
bộ 10 câu cũ của Thông tư 01/2024 trên index đã dựng ở trên:

```powershell
.venv\Scripts\python.exe scripts/hybrid_baseline.py evaluate --runtime-dir data/runtime/full_corpus --package-filter 01_2024_TT-BKHDT
.venv\Scripts\python.exe scripts/hybrid_baseline.py ask --runtime-dir data/runtime/full_corpus --package-filter 01_2024_TT-BKHDT --question "Hồ sơ mời quan tâm dịch vụ tư vấn qua mạng dùng Mẫu số nào?"
```

Ollama phải đang chạy. Container mới dùng cổng `127.0.0.1:6335`, tách khỏi
stack thực tập cũ. Volume ở `data/runtime/qdrant-server/` được Git ignore;
teammate dựng lại bằng cùng lệnh `index`. Bỏ `--qdrant-url` nếu muốn thử Qdrant
local mode không cần Docker. `index.json` ghi digest mô hình Ollama; lệnh hỏi
dừng nếu mô hình đã đổi sau khi lập chỉ mục. `content` hiện là mặc định và
chỉ dùng chunk nội dung; `mixed` lấy tối đa ba hồ sơ tiêu đề rồi bổ sung chunk. Hai số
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
  -PackageFilter '01_2024_TT-BKHDT' `
  -Question 'Hồ sơ mời quan tâm dịch vụ tư vấn qua mạng dùng Mẫu số nào?'
```

Launcher chỉ nạp khóa vào tiến trình và phục hồi môi trường khi kết thúc.
Teammate dùng file bí mật của riêng họ qua `-SecretFile`; không đưa khóa lên
GitHub. `deepseek-flash` là tên API của dòng DeepSeek V4.1 Flash hiện tại.
Lệnh này gửi câu hỏi và tối đa năm đoạn căn cứ đến DeepSeek; lệnh `ask` mặc
định chỉ liệt kê nguồn ứng viên và không gọi dịch vụ cloud.
Trong một ca thử, `deepseek-flash` chọn đúng Mẫu 3B và dẫn nguồn [5]; đây
chưa phải kết quả đánh giá mô hình sinh trên cả bộ 10 câu.

Để tạo báo cáo câu trả lời cho cả bộ 30 câu, dùng cùng launcher với
`-EvaluationFile` thay cho `-Question`:

```powershell
New-Item -ItemType Directory -Force data/derived/baseline | Out-Null
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/run-deepseek-baseline.ps1 `
  -SecretFile 'C:\duong-dan-rieng\deepseek.env' `
  -EvaluationFile config/baseline-evaluation.easy.draft.json `
  > data/derived/baseline/evaluation_easy_generation.json
```

Mỗi kết quả giữ câu hỏi, đáp án tham chiếu, câu trả lời, thứ tự chunk đã truy
xuất và các đoạn căn cứ. `citation_numbers_valid` chỉ xác nhận ký hiệu `[n]`
trỏ tới một căn cứ trong lượt chạy đó; nhóm vẫn phải đọc xem **nội dung đoạn
được dẫn có hỗ trợ kết luận hay không**. Một lượt chạy local trên chính bộ
30 câu đã dùng để tinh chỉnh có 30/30 chunk trong top 5 và 30/30 câu trả lời
dẫn ít nhất một chunk tham chiếu. Đây không phải accuracy trên tập độc lập.
Các câu hỏi không nêu đủ thông tư hoặc file biểu mẫu cần được ghi rõ phạm vi
trong phiên hỏi trước khi chấm khả năng tự định tuyến.

Khi rà báo cáo, với mỗi câu nhóm ghi nhận: (1) kết luận chính có khớp đáp án
tham chiếu; (2) các số `[n]` có dẫn đúng đoạn chứa thông tin đó; (3) bảng có
đúng hàng và cột; (4) công thức có đúng ký hiệu; (5) tiêu đề biểu mẫu/Excel
có đủ dòng xác định phạm vi; và (6) có mệnh đề phụ nào thiếu căn cứ hay không.
Các câu thiếu định danh văn bản hoặc hỏi hiệu lực từng điều khoản cần được
đánh giá riêng, không tính như câu Easy một căn cứ của bộ này.

Nguồn Office vẫn ở Hugging Face. SeaweedFS chỉ thêm khi nhóm cần kho S3
local. SQLite dùng cho lịch sử chat khi có quản lý phiên; Neo4j chờ thiết kế
KG. Compose dự án thực tập cũ không được khởi động bởi lệnh ở đây.

## Kiểm tra đầu vào và mở rộng chỉ mục

Sau khi sinh chunk, chạy báo cáo đầu vào embedding:

```powershell
.venv\Scripts\python.exe scripts/audit_embedding_inputs.py
```

Báo cáo local ở `data/derived/baseline/embedding_input_audit.json` cho biết số
view, độ dài ký tự và những bảng, hàng Excel bị chia ra nhiều view. Số ký tự
không phải số token của Jina. Adapter gửi `truncate: false`, nên khi Ollama
chạy, input vượt giới hạn model sẽ báo lỗi thay vì bị cắt ngầm. Cần thử truy
xuất riêng các bảng và biểu mẫu bị chia view trước khi coi index toàn corpus
đạt yêu cầu.

Có thể thêm `--probe-ollama` khi Ollama đang chạy để gửi view dài nhất của
mỗi loại chunk với `truncate: false`. Lần đo local hiện tại: 32.375 view từ
30.664 chunk; 299 chunk bảng và 64 chunk hàng Excel trải qua nhiều view.
Năm view dài nhất theo loại đều được model chấp nhận và trả vector 1.024 chiều.
Kết quả này xác nhận mẫu đầu vào, chưa xác nhận toàn bộ 32.375 view hoặc chất
lượng truy xuất bảng.

Indexer mặc định gửi tối đa **4 view**, tổng văn bản đầu vào tối đa **24.576
byte UTF-8 trong một request**, và từ chối view riêng lẻ quá **8.192 byte
UTF-8**. Các giới hạn
được kiểm tra trước khi gọi Ollama; có thể đổi bằng `--embedding-batch-size`,
`--max-input-utf8-bytes` và `--max-request-utf8-bytes`. Dù đặt batch 8, giới
hạn tổng byte vẫn tách request sớm khi cần. Lần audit local hiện tại ghi view
dài nhất 5.841 byte và profile dài nhất 5.400 byte, đều dưới ngưỡng mỗi input.
Không có view hay profile nào trong snapshot hiện tại vượt 8.192 byte. Probe
Ollama gửi riêng view dài nhất theo từng loại; số token lớn nhất trong năm
view thử là 1.864 (hàng Excel). Byte chỉ là ngưỡng tải bảo thủ, không phải
token của Jina. Nếu Ollama vẫn từ
chối một batch hoặc request hết thời gian chờ, adapter chia đôi batch và giữ
nguyên thứ tự vector. Nếu chỉ một view bị từ chối, lệnh dừng để kiểm tra và
chia chính view đó, giữ offset
truy ngược chunk. Ollama luôn nhận `truncate: false` để không cắt ngầm nội dung.

Có thể index một số nguồn đã chọn để đánh giá bảng và công thức trước khi chạy
toàn corpus. `--source-file` nhận đường dẫn tương đối ghi trong chunk manifest
và có thể lặp lại cho nhiều nguồn. Dùng `--runtime-dir` riêng cho mẫu đánh giá.

Ví dụ index Mẫu 3A và so sánh ba cách tìm trên tập câu hỏi nháp:

```powershell
.venv\Scripts\python.exe scripts/hybrid_baseline.py index `
  --package 01_2024_TT-BKHDT `
  --source-file 'Bidding_Law/01_2024_TT-BKHDT/Mau so 3A.doc' `
  --embedding-batch-size 8 --runtime-dir data/runtime/embedding_form_review
.venv\Scripts\python.exe scripts/hybrid_baseline.py evaluate `
  --runtime-dir data/runtime/embedding_form_review `
  --retrieval-mode content --search-strategy hybrid `
  --evaluation config/retrieval-review.sample.json
```

Lần chạy local trên mẫu này ghi 197 vector nội dung từ 152 chunk không rỗng.
Với ba câu hỏi đã chỉ ra chunk nguồn: dense và hybrid tìm cả ba trong top 5,
nhưng chỉ câu hỏi tên mẫu đúng ở top 1. Bảng và công thức \(S_j\) đứng thứ 3;
BM25 chỉ tìm 2/3 trong top 5. Riêng câu hỏi \(S_j\), công thức \(T\) đứng đầu
trong kết quả hybrid. Đây là lỗi thứ hạng cần đánh giá thêm trên nhiều biểu
mẫu trước khi điều chỉnh. `--retrieval-mode content` bỏ hồ sơ tiêu đề khỏi danh
sách căn cứ; chế độ `mixed` vẫn có thể đưa hồ sơ lên trước đoạn trả lời.

Lệnh index toàn corpus ở đầu tài liệu dùng `--all-packages` và runtime riêng;
ví dụ một file ở trên chỉ là phép thử nhanh. Indexer tạo collection mang mã phiên bản,
kiểm tra số điểm đã ghi, rồi mới thay `index.json` để lệnh `ask` đọc index mới.
Collection cũ vẫn còn để có thể quay lại. Nếu lần index bị ngắt, chạy lại cùng
lệnh và cùng runtime: indexer kiểm tra hash của chuỗi đã gửi Jina, dùng lại
những điểm khớp và chỉ sinh vector còn thiếu. Điểm đã có nhưng khác hash khiến
lệnh dừng để tránh trộn hai phiên bản dữ liệu. `index.json` chỉ được cập nhật
sau khi đếm đủ điểm. Hiện chưa chuyển Qdrant alias; `index.json` là con trỏ
của script local. Tên collection gắn với digest Jina, cấu hình BM25 và phiên
bản FastEmbed; lệnh hỏi cũng kiểm tra phiên bản FastEmbed. Chạy lại một chỉ
mục hoàn chỉnh chỉ xác minh và dùng lại các vector cũ.

Lần chạy local hiện tại ghi 32.375 vector nội dung và 211 vector hồ sơ. Báo cáo
`data/derived/baseline/vector_index_audit.json` đối chiếu số điểm Qdrant với
view nguồn theo từng loại chunk. 863 chunk trống chỉ chứa đoạn văn rỗng và
không có asset nên không tạo vector; số chunk có văn bản được index là 29.801.
Audit vector chỉ xác nhận độ phủ và snapshot đầu vào, không xác nhận đúng căn
cứ pháp lý hoặc chất lượng truy xuất.

Trên index toàn corpus, 10 câu hỏi nháp của Thông tư 01/2024 đạt 7/10 trong
top 5 khi tìm không lọc. Khi giới hạn `--package-filter 01_2024_TT-BKHDT`,
chúng đạt 10/10; Mẫu 3A đạt 3/3 trong top 5 khi thêm `--source-file-filter`.
Hai câu hỏi Excel đạt 2/2 trong top 5 khi chọn đúng workbook và bật
`--sheet-routing`. Các bộ câu hỏi còn nhỏ và có nhãn lấy từ chính corpus;
cần thiết kế bước chọn package/nguồn từ câu hỏi trước khi dùng retrieval toàn
corpus cho người dùng cuối.

Đánh giá workbook Excel riêng:

```powershell
.venv\Scripts\python.exe scripts/hybrid_baseline.py index `
  --package 07_2024_TT-BKHDT `
  --source-file 'Bidding_Law/07_2024_TT-BKHDT/05. Mẫu Báo cáo đấu thầu hàng năm_Bảng biểu.xlsx' `
  --embedding-batch-size 8 --runtime-dir data/runtime/xlsx_review
.venv\Scripts\python.exe scripts/hybrid_baseline.py evaluate `
  --runtime-dir data/runtime/xlsx_review --retrieval-mode content `
  --search-strategy hybrid --sheet-routing `
  --evaluation config/retrieval-xlsx-review.sample.json
```

`--sheet-routing` chỉ lọc khi câu hỏi nêu rõ “Biểu số ...”; nếu không có điểm
trong sheet đó thì truy vấn lại không lọc. Tùy chọn này hiện chỉ dùng với index
được tạo riêng từ các file Excel bằng `--source-file`; tránh loại nhầm biểu mẫu
DOCX trong index hỗn hợp. Trên workbook mẫu, chunk tiêu đề
Biểu 01 lên từ hạng 7 thành hạng 2; hàng xây lắp lên từ hạng 2 thành hạng 1.
Tập hai câu hỏi này chỉ chứng minh tên sheet giúp truy xuất workbook đang thử;
chưa đại diện cho mọi file Excel hoặc bảng trong DOCX.
