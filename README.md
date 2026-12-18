# Legal GraphRAG

## Tổng quan

Dự án xây dựng hệ thống hỏi đáp trên văn bản pháp luật Việt Nam. Hiện đã có pipeline
chuẩn bị dữ liệu và baseline truy xuất Jina + BM25 trên Qdrant. Knowledge Graph và
suy luận biểu tượng chưa được triển khai.

Quy trình dữ liệu hiện có:

```text
Tài liệu Office trên Hugging Face
  → trích xuất và chuẩn hóa
  → Markdown và bằng chứng kiểm tra trên máy local
  → chunk pháp lý, phụ lục và biểu mẫu trên máy local
  → embedding Jina và BM25 → Qdrant local → truy xuất căn cứ
```

Kho dữ liệu nguồn chấp nhận `.doc`, `.docx` và `.xlsx`. Các tệp Markdown, conversion,
chunk, báo cáo kiểm tra và dữ liệu runtime đều được sinh lại trên từng máy và không được
đưa lên GitHub.

## Phạm vi hiện tại

- Đồng bộ corpus Office từ Hugging Face.
- Chuyển `.doc` cũ sang `.docx` bằng Microsoft Word và kiểm tra chỉ số cấu trúc trước/sau.
- Trích xuất đoạn văn, bảng, ảnh, công thức, footnote và attachment.
- Giữ cấu trúc sheet, merged range, công thức, cached value và data validation của XLSX.
- Sinh Markdown theo đúng cây thư mục nguồn, sử dụng đường dẫn tương đối.
- Chia văn bản luật theo Điều/Khoản/Điểm và chia phụ lục, biểu mẫu theo cửa sổ nội dung.
- Kiểm tra coverage của nguồn, Markdown, bảng, công thức, workbook và chunks.
- Sinh dense embedding bằng Jina qua Ollama, sparse BM25 và lưu vào Qdrant.
- Thử truy xuất và sinh câu trả lời bằng DeepSeek khi có khóa riêng.

Neo4j, API và giao diện chưa được triển khai. Bộ câu hỏi đánh giá baseline còn là bản
nháp cần nhóm kiểm tra đáp án và căn cứ.

## Yêu cầu hệ thống

- Windows và PowerShell.
- Microsoft Word, dùng cho quá trình chuyển đổi `.doc → .docx`.
- Git.
- Python 3.11.
- `uv` để quản lý môi trường và dependency.
- Docker Desktop và Ollama để dựng baseline Qdrant + Jina.

Pipeline sẽ dừng nếu máy không có Microsoft Word; hệ thống không tự động chuyển sang một
converter khác vì kết quả có thể khác giữa các máy.

## Cấu trúc thư mục

```text
backend/app/core/          cấu hình ứng dụng
backend/app/ingestion/     trích xuất, chuẩn hóa, parser và chunker
backend/tests/             unit test cho ingestion và chunking
scripts/                   lệnh đồng bộ, ingest, audit và sinh chunks
docs/                      tài liệu kiến trúc và thiết kế ingestion

data/source_packages/      corpus Office tải từ Hugging Face
data/derived/conversions/  DOCX chuyển đổi từ DOC và báo cáo conversion
data/derived/markdown/     Markdown và media đã trích xuất
data/derived/chunks/       chunks, hierarchy và manifest
data/artifacts/            block JSON, báo cáo extraction và validation queue
data/runtime/              dữ liệu Qdrant và con trỏ index local
```

Toàn bộ nội dung dưới `data/` được sinh trên local và đã được cấu hình ignore, ngoại trừ
các tệp `.gitkeep` dùng để giữ cấu trúc thư mục.

## Dựng dữ liệu và Qdrant từ bản clone mới

Chạy các lệnh sau trong PowerShell tại thư mục gốc repository. GitHub lưu code,
cấu hình và câu hỏi mẫu; Hugging Face lưu tài liệu Office. Markdown, chunks,
embedding và volume Qdrant được sinh trên máy của mỗi thành viên.

### 1. Clone repository

```powershell
git clone https://github.com/NazunaAmemiya/Neuro-Symbolic-RAG.git
Set-Location Neuro-Symbolic-RAG
```

### 2. Cấu hình môi trường

```powershell
Copy-Item .env.example .env
notepad .env
```

`HF_REPO_ID` đã nằm trong `config/corpus.lock.json`; có thể giữ giá trị trống trong
`.env`. Chỉ điền `HF_TOKEN` nếu dataset yêu cầu xác thực. Không commit token.

```dotenv
HF_REPO_ID=
HF_TOKEN=
```

`config/corpus.lock.json` đã ghim repo, commit Hugging Face và hash của 211 file
Office hợp lệ. Nếu không đặt `HF_REPO_ID`, lệnh đồng bộ dùng repo trong lock;
file khóa Office bắt đầu bằng `~$` được bỏ qua. Script sẽ dừng nếu bản local
khác số file hoặc hash đã ghim. Đổi corpus cần cập nhật lock và chạy lại pipeline.

Cài dependency bằng Python 3.11:

```powershell
uv sync --python 3.11 --extra dev --extra baseline
```

### 3. Chuẩn bị corpus và chunks

Hai bảng hiệu lực do nhóm đã kiểm tra (`vbpl 1-15.xlsx`, `vbpl 16-31.xlsm`)
phải được chia sẻ riêng và đặt vào `data/reference/legal_status/` với đúng tên.
Chúng không có trong GitHub hoặc Hugging Face. Nếu thiếu, metadata hiệu lực
của chunk sẽ không tái tạo đúng như bản của nhóm.

```powershell
.venv\Scripts\python.exe scripts/convert_vbpl_status.py
.venv\Scripts\python.exe scripts/sync_source_documents.py
.venv\Scripts\python.exe scripts/ingest_documents.py --formula-reviews config/formula_reviews.json
.venv\Scripts\python.exe scripts/generate_chunks.py
.venv\Scripts\python.exe scripts/audit_chunks.py
```

Các lệnh trên tạo dữ liệu local để kiểm tra và làm đầu vào embedding:

```text
data/source_packages/       tài liệu Office gốc từ Hugging Face
data/reference/legal_status/ hai bảng hiệu lực được rà soát thủ công, lưu local
data/derived/conversions/   DOCX chuyển đổi và *.conversion.json
data/derived/markdown/      Markdown và media đi kèm
data/derived/chunks/        chunks và manifest
data/derived/audits/        kết quả audit, chia theo loại dữ liệu
data/artifacts/             blocks.jsonl, report.json và validation_summary.json
data/runtime/               Qdrant, index và trạng thái chạy local
data/tooling/               Python/cache/venv công cụ local
```

Registry xác nhận công thức theo hash nguồn đã được chia sẻ tại
`config/formula_reviews.json`. Không cần chạy lại `curate_formula_reviews.py` khi chỉ
muốn tái tạo kết quả từ corpus và registry hiện tại.

Mỗi file `.doc` được chuyển sang một DOCX có tên dựa trên SHA-256 của nguồn. Đường dẫn
conversion tương ứng được ghi tại `metadata.converted_docx` trong `report.json`.

### 4. Tạo embedding và lưu vào Qdrant

Mở Docker Desktop và bảo đảm Ollama đang chạy. `ollama pull` chỉ tải model;
`index` mới là lệnh sinh vector và ghi vào Qdrant. Lệnh index toàn corpus
có thể mất nhiều thời gian; nếu gián đoạn, chạy lại cùng lệnh và cùng thư mục
runtime để dùng lại các vector đã ghi khớp hash.

```powershell
ollama pull corvojaeger/jina-embeddings-v5-text-small
docker compose -f compose.yaml up -d qdrant
.venv\Scripts\python.exe scripts/audit_embedding_inputs.py
.venv\Scripts\python.exe scripts/hybrid_baseline.py index --all-packages `
  --qdrant-url http://127.0.0.1:6335 `
  --runtime-dir data/runtime/full_corpus
.venv\Scripts\python.exe scripts/audit_vector_index.py `
  --runtime-dir data/runtime/full_corpus
```

Audit cuối cần trả `"pass": true`. Bản index đã đo trên máy nhóm có 32.375
vector nội dung và 211 vector hồ sơ; kết quả trên máy khác cần đối chiếu với
snapshot corpus, chunks và model tương ứng. Qdrant lưu volume ở
`data/runtime/qdrant-server/`; `data/runtime/full_corpus/index.json` lưu
tên collection và thông tin model. Hai đường dẫn đều được Git ignore.

Thử truy xuất trên index vừa dựng:

```powershell
.venv\Scripts\python.exe scripts/hybrid_baseline.py ask `
  --runtime-dir data/runtime/full_corpus `
  --question 'Theo Thông tư 134/2026/TT-BTC, Mẫu số 1A dùng để lập hồ sơ gì?'
.venv\Scripts\python.exe scripts/hybrid_baseline.py evaluate `
  --runtime-dir data/runtime/full_corpus `
  --evaluation config/baseline-evaluation.easy.draft.json
```

File 30 câu là bản nháp có căn cứ từ source, chưa được teammate nghiệm thu.
Lệnh `evaluate` hiện đo vị trí chunk/tệp nguồn được truy xuất, không chấm độ
đúng của câu trả lời. Xem [hướng dẫn baseline](docs/hybrid-baseline.md) để hiểu
các chế độ tìm, giới hạn batch và cách chạy DeepSeek.

### 5. Kiểm tra dữ liệu nguồn khi cần

```powershell
uv run python scripts/audit_hf_coverage.py
uv run python scripts/audit_markdown_fidelity.py
uv run python scripts/audit_xlsx_fidelity.py
uv run python scripts/audit_formulas.py
uv run pytest
```

Các báo cáo audit được lưu dưới `data/derived/audits/`. Kết quả đạt yêu cầu kỹ thuật có nghĩa là
đường dẫn nguồn, hash, block, bảng, media và công thức đã được bảo toàn theo phạm vi của
từng audit; kết quả này không thay thế bước kiểm tra trực quan hoặc xác minh nội dung pháp
lý.

### 6. Mở dữ liệu để kiểm tra

```powershell
explorer data\source_packages
explorer data\derived\conversions
explorer data\derived\markdown
explorer data\artifacts

Get-ChildItem data\derived\conversions -Recurse -Filter *.conversion.json
Get-Content data\artifacts\validation_summary.json
```

Nội dung cần đối chiếu gồm:

- `.doc` gốc và `.docx` sau chuyển đổi;
- tài liệu Office gốc và Markdown tương ứng;
- bảng có merged cell hoặc bảng lồng nhau;
- công thức OMML, công thức dạng ảnh và biểu thức trong XLSX;
- phụ lục, biểu mẫu và attachment nhúng;
- cảnh báo được ghi trong `report.json` và `validation_summary.json`.

Không chạy `curate_formula_reviews.py` trước khi đối chiếu công thức. Script này tái tạo
các bản phiên âm đã có theo hash nguồn, không phải bằng chứng cho một lần kiểm tra độc lập.

## Review lại công thức khi nguồn thay đổi

Chỉ cần làm lại bước review khi tài liệu hoặc công thức nguồn đã đổi. Sau khi
đối chiếu bằng mắt với Office gốc, cập nhật registry và sinh lại artifacts:

```powershell
uv run python scripts/curate_formula_reviews.py
uv run python scripts/ingest_documents.py --formula-reviews config/formula_reviews.json
uv run python scripts/audit_formulas.py --formula-reviews config/formula_reviews.json
uv run python scripts/generate_chunks.py
uv run python scripts/audit_chunks.py
uv run pytest
```

`audit_chunks.py` phải trả về `failed_documents: 0` trước khi chuyển sang embedding hoặc
indexing. Báo cáo kiểm tra nằm tại `data/derived/audits/chunks/chunk_audit.json`.

## Baseline truy xuất

`compose.yaml` tạo Qdrant riêng của dự án trên cổng `127.0.0.1:6335`. Dữ liệu
container nằm trong `data/runtime/qdrant-server/`, không đưa lên GitHub. Sau khi
clone, đồng bộ corpus theo lock và sinh lại chunks bằng các lệnh trên, xem
`docs/hybrid-baseline.md` để tìm hiểu cấu trúc Jina + BM25, chạy câu hỏi mẫu và
thử sinh câu trả lời. DeepSeek dùng khóa từ file bên ngoài repo; lệnh mặc định
chỉ trả căn cứ ứng viên. SeaweedFS và Neo4j chưa thuộc runtime của baseline này.

## Nguyên tắc xử lý dữ liệu

Chunking sử dụng trực tiếp `blocks.jsonl` và `report.json` của lần ingest đã chuẩn bị.
Mọi review công thức phải được áp dụng ở bước ingest trước khi sinh chunk. Tham số
`--formula-reviews` của lệnh sinh chunk chỉ được giữ để tương thích lệnh cũ.

Định dạng chunk phiên bản 3 dùng chung `owned_blocks`, `context_block_ids`,
`owner_node_id` và `parent_node_ids` trong metadata. Heading cha thuộc node cha;
chunk con tham chiếu ngữ cảnh qua ID. Bảng/công thức giữ chunk riêng và tham chiếu tối đa
hai đoạn văn ở mỗi phía trong cùng node, kể cả khi có media xen giữa, cùng heading của
node sở hữu và các đoạn dẫn ở node cha. Toàn bộ mục truy cập được qua bảng `nodes` trong
`source_units.json`. Workbook gom các hàng
liên tiếp theo sheet; chưa tự suy đoán header của từng vùng bảng.

Mỗi thư mục chunk có thêm `source_units.json`, chứa chuỗi block nguyên vẹn và ánh xạ
chủ sở hữu. Manifest ghi hash của blocks, report và cấu hình chunking. Audit kiểm tra thứ tự, ownership,
nội dung nguồn và các tham chiếu ngữ cảnh. `failed_documents: 0` xác nhận bảo toàn dữ liệu;
`indexing_ready` vẫn là `false` vì các gate nghiệm thu nguồn và đánh giá chất
lượng chưa hoàn tất; đây không phải lỗi ngăn chạy baseline thử nghiệm. Ngưỡng
gom 4.000 ký tự cho biểu mẫu là ngưỡng mềm; đơn vị pháp lý và
block lớn được giữ nguyên, không cắt theo số ký tự.

`display_text` và `embedding_text` được kiểm tra lại từ payload nguồn. Metadata có thêm
`embedding_views`: các đoạn tối đa 3.200 ký tự với tối đa 800 ký tự ngữ cảnh, có offset
để ghép lại đầy đủ nội dung. Đây là biểu diễn trung gian; adapter của embedding model
vẫn phải kiểm tra token trước khi gửi. Bảng hoặc đơn vị pháp lý gốc không bị thay đổi.
Các mảnh dài có thể đi qua ranh giới ô; hệ thống phải dùng owner và offset để lấy lại
nguyên bảng khi retrieve. Chưa tự nhận diện header hoặc cắt bảng theo ý nghĩa của hàng.

### Nguồn và định danh

Hugging Face chỉ lưu tài liệu Office gốc. Mỗi nguồn được định danh bằng đường dẫn tương
đối và hash nội dung, vì vậy các file trùng tên trong những thư mục khác nhau không ghi đè
lên nhau. Mỗi phụ lục hoặc biểu mẫu được liên kết với văn bản chính thông qua `package_id`
và `parent_document_id`.

### DOC và DOCX

Microsoft Word thực hiện conversion `.doc → .docx`. Báo cáo `*.conversion.json` lưu số
trang, đoạn, bảng, shape, field, footnote và các chỉ số cấu trúc khác trước và sau khi lưu.
Conversion chỉ được chấp nhận khi các chỉ số bắt buộc không thay đổi.

### Công thức

Công thức OMML được giữ cùng source locator và bản LaTeX ứng viên. Công thức dạng ảnh giữ
nguyên byte gốc; WMF/EMF có thêm PNG preview trên Windows. OCR công thức chỉ là tùy chọn:

```powershell
uv sync --python 3.11 --extra dev --extra formula-ocr
uv run python scripts/ingest_documents.py --formula-ocr pix2tex
```

Kết quả OCR không được dùng làm dữ liệu xác nhận nếu chưa đối chiếu với tài liệu gốc.
Review công thức được ràng buộc bằng SHA-256 của nguồn và nội dung công thức; review cũ
không được áp dụng nếu tài liệu hoặc media thay đổi.

### Bảng và workbook

Bảng DOCX giữ tọa độ ô, row span, column span và bảng lồng nhau.
Ảnh và công thức dạng ảnh được hiển thị ngay trong ô sở hữu; thứ tự văn bản, ảnh và bảng
lồng trong ô được bảo toàn. Audit Markdown kiểm tra thêm số lần ảnh xuất hiện trong bảng.
XLSX giữ tên sheet, tọa
độ ô, công thức, cached value, merged range, data validation, hàng/cột ẩn và media đóng
gói. Không coi cached value là kết luận pháp lý có thẩm quyền.

### Chunking

Văn bản pháp luật được phân tích theo cây Điều/Khoản/Điểm. Phụ lục, biểu mẫu Word và
workbook dùng content window nhưng vẫn giữ liên kết về văn bản cha. Bảng và công thức được
tạo thành chunk độc lập, kèm locator, cấu trúc, asset và trạng thái review.

Chunk audit yêu cầu mỗi source block xuất hiện đúng một lần, không có block lạ, không mất
asset, và không thay đổi metadata của bảng hoặc công thức. Những bảng có hình thức giống
header hoặc boilerplate vẫn được giữ lại cho đến khi có quy tắc phân loại được kiểm chứng.

## Quy tắc lưu trữ

```text
GitHub                 source code, test, cấu hình mẫu và tài liệu hướng dẫn
Hugging Face           tài liệu Office gốc
data/source_packages/  snapshot nguồn trên local
data/derived/          conversion, Markdown, audit và chunks trên local
data/artifacts/        bằng chứng extraction và validation trên local
data/runtime/          volume database và container trên local
```

Không commit corpus, Markdown, chunks, database, index hoặc container volume. Khi bổ sung
Neo4j, SQLite hoặc object storage, repository chỉ lưu source/configuration dùng để
khởi tạo lại; trạng thái runtime tiếp tục nằm dưới `data/runtime/`.
