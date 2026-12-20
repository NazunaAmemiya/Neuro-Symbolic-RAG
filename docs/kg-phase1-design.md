# Thiết kế KG giai đoạn 1 — bản để nhóm rà soát

## Mục đích và phạm vi

KG phục vụ ba mục tiêu của giai đoạn 1: biểu diễn một phần cấu trúc corpus,
grounding thực thể/quan hệ từ câu hỏi và kiểm tra một số phép suy luận có căn cứ.
Đây là bản thiết kế, chưa phải kết quả đã triển khai hay đo chất lượng. Đợt thử
đầu dùng văn bản chính `01_2024_TT-BKHĐT.docx` cùng hai file `Mau so 3A.doc`,
`Mau so 3B.doc` trong gói `01_2024_TT-BKHDT`. Snapshot local hiện có 376
node cấu trúc và 610 chunk trong ba file này; chunk chỉ là nguồn chứng cứ,
không phải 610 node phải nạp vào Neo4j. Mã và hợp đồng dữ liệu vẫn phải đọc
được gói khác mà không sửa logic lõi. Mở rộng sang gói thứ hai khi cần thử
trùng mã mẫu hoặc quan hệ pháp lý liên văn bản.

Thiết kế này giữ các yêu cầu ở mục 5–8 và 16 của `specification.md`: cây pháp
lý, quan hệ có kiểu và chứng cứ, mở rộng đồ thị theo nhu cầu, phân bổ chứng cứ
riêng với truy xuất. Nó bổ sung liên kết nguồn chính với file phụ lục, biểu mẫu
và workbook mà đặc tả ban đầu chưa mô tả.

## Đầu vào và định danh

- `data/derived/chunks/manifest.json` liệt kê file nguồn, `document_id`,
  `package_id`, `source_role` và đường dẫn artifact. `source_units.json` có
  `nodes`, `parent_id`, `owners`, thứ tự block và registry hiệu lực; `chunks.jsonl`
  nối chunk với `owner_node_id`, các node cha và vị trí nguồn.
- Gốc Office trên Hugging Face là nguồn thẩm quyền; dữ liệu đã chuẩn bị và graph
  dựng local từ revision/hash được khóa. Không lấy Markdown làm nguồn suy luận
  quan hệ. Mọi lần dựng ghi hash manifest/chunk, phiên bản builder và thời điểm.
- Dùng `document_id`/`node_id` hiện có làm định danh nội bộ trong một snapshot;
  giữ thêm `package_id` và `source_file` để đối chiếu qua snapshot. Không dùng
  riêng tên file hay riêng mã mẫu làm khóa vì chúng có thể trùng.

## Node và cạnh

| Node | Nguồn và vai trò |
| --- | --- |
| `Document` | Văn bản pháp lý chính của một gói. |
| `Part`, `Chapter`, `Section`, `Article`, `Clause`, `Point` | Node pháp lý thực sự có trong `source_units.json`; không sinh cấp còn thiếu. |
| `AttachmentFile` | Mỗi file phụ lục, biểu mẫu Word hoặc workbook Excel; có `source_role`, `source_file`, `parent_document_id`. |
| `ContentSection`, `Worksheet` | Node cấu trúc trong file đính kèm nếu parser đã ghi nhận. Chưa tự khẳng định mỗi heading là một biểu mẫu độc lập. |

`CONTAINS` đi theo `parent_id` trong từng file. `ATTACHED_TO` nối
`AttachmentFile` tới `Document` theo catalog đã xác định một file chính cho
mỗi gói. Cạnh này chỉ nói về tổ chức nguồn; muốn phát biểu pháp lý “ban hành
kèm theo” phải có nội dung nguồn chứng minh. File biểu mẫu và workbook vẫn là
node riêng, kể cả khi cùng mang một mã mẫu.

Các cạnh `BAI_BO`, `THAY_THE`, `SUA_DOI_BO_SUNG`, `VIEN_DAN` có thể nối hai
node pháp lý ở mức phù hợp. Mỗi cạnh phải ghi node nguồn/đích, loại quan hệ,
`evidence_chunk_id`, `source_document_id`, vị trí nguồn, cách trích xuất và
trạng thái review. Candidate được lưu riêng; **chỉ cạnh đã review mới tham gia
suy luận và trả lời**. Từ khóa trong một chunk hoặc đường dẫn thư mục không đủ
để tạo cạnh pháp lý. Chưa tự suy ra cạnh `MENTIONS_FORM`: đề cập mã mẫu mà
thiếu thông tư/file đích rõ ràng phải ở trạng thái mơ hồ để review.

## Grounding từ câu hỏi

1. Nhận diện số hiệu văn bản, Điều và mã biểu mẫu trong phạm vi pilot; nhận
   diện thêm loại quan hệ được hỏi và chiều của nó. Giữ cả chuỗi gốc lẫn dạng
   chuẩn hóa. Khoản/Điểm và thời điểm hỏi là phạm vi mở rộng sau pilot.
2. Tìm ứng viên theo định danh gói, nhãn cấu trúc và file nguồn. Một mã như
   “Mẫu 3A” chỉ trở thành duy nhất sau khi xác định văn bản và vị trí trong file.
3. Trả tập ứng viên có bằng chứng khớp, hoặc `ambiguous`, `not_in_corpus`;
   không chọn một văn bản chỉ vì vector có điểm cao nhất khi câu hỏi nêu mã
   văn bản khác. Quan hệ cấu trúc phải có cạnh/đường đi thật trong Neo4j;
   quan hệ pháp lý chỉ khớp cạnh đã review và có chunk chứng minh.
4. Lưu dấu vết các ứng viên bị loại và lý do để kiểm tra lại quyết định.

## Suy luận giới hạn và hướng tích hợp sau này

Trong giai đoạn 1, module grounding tra Neo4j; một phép thử riêng lấy chunk
Qdrant làm anchor rồi duyệt cây Neo4j có giới hạn để đề xuất thêm chunk ngữ
cảnh cùng file. Đây là symbolic reasoning giới hạn theo hướng graph traversal.
Chưa đưa ứng viên graph vào generation của baseline hoặc dùng nó để kết luận
hiệu lực pháp lý.

Ở giai đoạn tích hợp sau này, Qdrant dense/BM25 tiếp tục tìm chunk trực tiếp.
Chunk đó là điểm neo tới `owner_node_id`; KG trả trước descriptor nhỏ gồm cha,
các con cùng cấp, quan hệ có kiểu, ID chứng cứ và kích thước ước tính. Bộ phân
bổ chứng cứ mới chọn nội dung cần đọc từ chunk/local source units, giữ căn cứ
trực tiếp, căn cứ cho quan hệ và bối cảnh cha thành các nhóm riêng. Nó không tự
nạp cả Điều dài vào prompt. Câu hỏi liệt kê phải kiểm tra đủ phạm vi các con;
câu hỏi nhiều ý phải giữ ít nhất một căn cứ cho từng ý. Nếu không đủ chỗ hoặc
thiếu chứng cứ, trả thiếu căn cứ rõ ràng thay vì suy diễn từ descriptor.

Phép suy luận đầu tiên chỉ gồm: tìm tổ tiên và con trực tiếp; kiểm tra một
biểu mẫu/file thuộc gói nào. Quan hệ pháp lý liên văn bản sẽ được thử sau khi
thêm văn bản thứ hai và review chunk chứng minh. Trạng thái hiệu lực ở registry
hiện chủ yếu thuộc cấp văn bản. Với
“hết hiệu lực một phần”, không truyền trạng thái đó xuống mọi Điều hay mọi
biểu mẫu. Không kết luận hiệu lực của từng mục khi chưa có quan hệ tác động,
phạm vi và thời điểm được xác minh. Một `ATTACHED_TO` cũng không tự chứng
minh phụ lục còn hay hết hiệu lực.

## Dựng lại và kiểm tra

Graph và Neo4j volume nằm local, được dựng lại từ source/config đã commit;
không đưa dữ liệu sinh ra lên GitHub. Builder phải idempotent, kiểm tra node
mồ côi, ID trùng, cạnh sai gói, cạnh pháp lý thiếu chứng cứ và chunk chứng
cứ không còn trong snapshot. Chạy thử trên graph hoặc database mới; không
ghi đè volume hiện có khi chưa kiểm tra đích.

Tạo bộ đánh giá riêng cho đợt đầu gồm câu hỏi về cấu trúc, gắn hai biểu mẫu,
quan hệ `CONTAINS`/`ATTACHED_TO` và văn bản ngoài phạm vi. Sau khi thêm gói
thứ hai mới kiểm thử trùng mã mẫu, quan hệ pháp lý có/không có review và hiệu
lực một phần. Mỗi câu ghi node/cạnh/chunk kỳ vọng cùng trạng thái `answer`,
`ambiguous` hoặc `insufficient_evidence`. Việc so sánh baseline Qdrant với
baseline + KG bằng hit@k, relation hit, evidence coverage, citation validity
và thời gian từng bước thuộc giai đoạn tích hợp sau. Không dùng 30 câu Easy
đã giúp chỉnh baseline làm bằng chứng duy nhất cho cải thiện KG.

## Thứ tự triển khai sau khi chốt thiết kế

1. Xuất graph cấu trúc có thể audit từ artifact local; so số node/cạnh với
   manifest và chạy kiểm tra nguồn–đích.
2. Nạp graph đó vào Neo4j local bằng lệnh có thể chạy lại trên bản clone mới.
3. Thêm grounding và các trạng thái mơ hồ/không có trong corpus.
4. Thêm truy vấn cấu trúc giới hạn và bộ đánh giá riêng cho đợt đầu.
5. Mở rộng sang gói thứ hai và candidate relation; review rồi mới cho cạnh
   pháp lý đã review vào suy luận.
6. Tích hợp lazy expansion/evidence allocation với baseline ở giai đoạn tiếp
   theo; đây không phải điều kiện để chứng minh grounding giai đoạn 1.

**Ranh giới đã chốt cho đợt đầu:** một văn bản chính và hai file mẫu 3A, 3B;
`AttachmentFile` là mức nhận diện an toàn đầu tiên. Biểu mẫu nằm trong một file
được nâng thành node riêng sau khi có quy tắc xác định ranh giới đáng tin cậy.
Chỉ quan hệ pháp lý đã review mới được dùng để suy luận.
