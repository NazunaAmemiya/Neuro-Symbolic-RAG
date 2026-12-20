# Chạy KG mẫu giai đoạn 1

KG mẫu dùng văn bản chính Thông tư 01/2024/TT-BKHĐT và hai file Mẫu 3A, 3B.
Đây là graph cấu trúc để thử grounding và đi theo `CONTAINS`/`ATTACHED_TO`;
chưa có quan hệ pháp lý bãi bỏ, thay thế hoặc suy luận về hiệu lực.

Sau khi clone, dựng corpus, ingest và chunk theo README, chạy tại thư mục gốc:

```powershell
uv sync --python 3.11 --extra dev --extra baseline --extra graph
.venv\Scripts\python.exe scripts/build_kg_pilot.py
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/start-kg.ps1
.venv\Scripts\python.exe scripts/load_kg_pilot.py
.venv\Scripts\python.exe scripts/ground_kg_question.py `
  "Theo Thông tư 01/2024/TT-BKHĐT, Mẫu số 3A thuộc văn bản nào?"
.venv\Scripts\python.exe scripts/ground_kg_question.py `
  "Theo Thông tư 01/2024/TT-BKHĐT, Điều 2 thuộc Chương nào?"
.venv\Scripts\python.exe scripts/kg_retrieval_pilot.py `
  "Theo Thông tư 01/2024/TT-BKHĐT, Mẫu số 3A dùng cho loại hồ sơ nào?"
```

Neo4j và Qdrant nằm trong cùng project Docker `neuro_symbolic_rag`.
`compose.kg.yaml` chỉ bổ sung service Neo4j; script khởi động đọc cả hai
file Compose. Neo4j Browser: `http://127.0.0.1:7475`. Người dùng là `neo4j`;
mật khẩu tự sinh ở `data/runtime/neo4j/password.txt` trên **máy đang chạy**.
Không gửi mật khẩu hoặc thư mục `data/runtime` lên GitHub. Neo4j Bolt dùng
`127.0.0.1:7688`. Lần khởi động đầu có thể mất hơn một phút; nếu lệnh load
báo chưa kết nối được, đợi Neo4j báo `Started.` rồi chạy lại lệnh load.

Graph JSON để review nằm ở `data/derived/kg-phase1/graph.json`. Lệnh build
đọc `config/kg-phase1-pilot.json`; muốn đổi phạm vi thử, sửa cấu hình chọn
file nguồn rồi dựng lại. Bộ nạp từ chối ghi đè một graph khác đã có trong
Neo4j. Khi nguồn thay đổi, xuất graph mới và kiểm tra database/backup trước
khi quyết định thay thế; không xóa volume một cách tự động.

Kết quả grounding tách `entity_grounding` (node được nhận diện),
`relation_intent` (loại cạnh và chiều quan hệ được hỏi), `matched_paths`
(đường đi thực tế trong Neo4j) và `claim_scope` (phạm vi được phép kết luận).
Trạng thái có thể là `matched`, `no_match`, `ambiguous`, `not_in_corpus`,
`no_relation_mention`, `no_edge` hoặc `no_reviewed_relation`. Với
`ATTACHED_TO`, `claim_scope` chỉ là liên kết tổ chức nguồn; không tự khẳng
định biểu mẫu được ban hành hoặc còn hiệu lực pháp lý. Quan hệ bãi bỏ/thay
thế/sửa đổi/viện dẫn chỉ được coi là khớp khi KG có cạnh đã review và có
`evidence_chunk_id`. Với câu hỏi liên văn bản hoặc hiệu lực một phần, cần
mở rộng KG và review chứng cứ trước.

`kg_retrieval_pilot.py` chạy baseline Qdrant, lấy các chunk đầu làm anchor,
giới hạn anchor theo file biểu mẫu đã grounding, rồi duyệt các cạnh `CONTAINS`
trong Neo4j tối đa sáu bước. Kết quả tách `qdrant_citations`,
`graph_expansion` và `related_context_chunks`: nhóm có thể thấy chính xác
chunk ngữ cảnh nào được đề xuất thêm và nó đến từ anchor nào. Đây là
ứng viên chứng cứ; script chưa đưa chúng vào DeepSeek hoặc khẳng định câu trả
lời pháp lý từ graph. Nếu Ollama chưa chạy, mở Ollama trước lệnh này.
