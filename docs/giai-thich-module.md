# Giải thích chi tiết từng module

Tài liệu này mô tả **đã làm gì** trong mỗi module, **vì sao làm như vậy** và **mã nằm ở tệp nào**.
Bảng trạng thái và số đo nằm ở [modules.md](modules.md); danh sách thư viện và nguồn tải ở
[dependencies.md](dependencies.md).

## 0. Bức tranh chung

Ứng dụng gồm hai chương trình và một thư viện dùng chung, đặt trong một uv workspace:

```
contract-reviewer/
├── shared/   cr_shared  – lược đồ Pydantic dùng chung (hợp đồng giao tiếp client ↔ host)
├── client/   cr_client  – ứng dụng desktop (giao diện, xử lý .docx, agent, lưu trữ)
├── host/     cr_host    – gateway của máy chủ suy luận (FastAPI trước Ollama, chạy trong Docker)
├── tools/               – script sinh dữ liệu, đánh giá, máy chủ giả
├── tests/               – unit / ui / integration / host
└── packaging/           – đóng gói PyInstaller
```

Luồng một lần rà soát, từ lúc mở tệp tới lúc xuất Word:

```
.docx ──► Module 3: parse → chuẩn hóa → đánh số → tách điều khoản
      ──► Module 4: đồ thị LangGraph
             classify (máy chủ) → hỏi người dùng nếu chưa chắc → luật cứng (rule engine)
             → điều khoản thiếu → RAG cho từng điều khoản → audit song song (máy chủ)
             → kiểm chứng trích dẫn → gộp, sắp xếp
      ──► Module 5: lưu ngay từng phát hiện vào SQLite
      ──► Module 2: hiện thẻ rủi ro + highlight; người dùng Chấp nhận / Sửa / Bỏ qua; hỏi đáp agent
      ──► Module 3: xuất Word có comment đúng đoạn trích
```

Máy chủ (Module 8) chỉ nhận **một điều khoản + ngữ cảnh RAG** mỗi lần, qua HTTPS, có token; không
bao giờ nhận cả hợp đồng, không ghi nội dung vào log.

"Nội bộ" ở đây nghĩa là máy chủ AI nằm **trong mạng của doanh nghiệp** (không phải cloud), không
phải mỗi máy đều có AI: SQLite nằm trên từng máy người dùng, còn máy chủ GPU chỉ có một và các máy
khác gọi tới qua LAN hoặc VPN. Cách bố trí và các lớp bảo vệ dữ liệu: [mục 9](#9-triển-khai-nhiều-máy-và-bảo-vệ-dữ-liệu).

---

## Module 1 — Nền tảng

**Mục tiêu:** dựng khung dự án để cả nhóm cùng làm, chốt lược đồ dữ liệu dùng chung trước khi viết
các module khác, và kiểm chứng cách gửi nhiều điều khoản song song có giới hạn.

**Đã làm:**

1. **uv workspace 3 gói** (`shared`, `client`, `host`), khóa toàn bộ phiên bản trong `uv.lock`;
   Python 3.12. Đặt `exclude-newer` để chỉ nhận bản phát hành đã công bố ít nhất ~1 tuần (giảm rủi ro
   gói vừa bị chèn mã độc).
2. **Lược đồ dùng chung** (Pydantic v2), chia 3 nhóm:
   - *Tài liệu*: `Span` (vị trí trích dẫn: id đoạn + offset), `Paragraph`, `ClauseItem`.
     Offset tính trên văn bản đã chuẩn hóa NFC, nửa mở `[start, end)`.
   - *Kết quả rà soát*: `ContractMeta` (loại HĐ, bên mình, HĐ thương mại hay không, ngày giao kết),
     `RiskFinding`, `MissingClause`, `ContractReviewResult`, cùng đầu ra có kiểu của từng task
     (`ClassifyOutput`, `AuditClauseOutput`, `MissingClauseOutput`).
   - *API v1 client ↔ host*: `InferRequest/Response` (task `CLASSIFY`, `AUDIT_CLAUSE`,
     `MISSING_CLAUSE`), `ChatRequest/Response` (một bước của agent hỏi đáp, có `ToolSpec`/`ToolCall`),
     `EmbedRequest/Response`, `HealthResponse`, `ErrorResponse`. Mọi model đặt `extra="forbid"` để
     trường lạ bị từ chối ngay.
3. **Giới hạn song song**: `bounded_gather` = `asyncio.gather` + `Semaphore`, giữ đúng thứ tự kết
   quả, lỗi giữa chừng thì hủy các tác vụ còn lại. Mini-lab chạy 10 điều khoản giả với tối đa 3
   tác vụ cùng lúc.
4. **Chất lượng mã**: ruff (lint + định dạng, dòng 100 ký tự), pytest + pytest-qt, pre-commit,
   GitHub Actions trên `windows-latest`.

**Tệp mã:**

| Tệp | Vai trò |
|---|---|
| [pyproject.toml](../pyproject.toml) | Khai báo workspace, nhóm phụ thuộc `dev`/`build`, cấu hình ruff, pytest, coverage |
| [shared/pyproject.toml](../shared/pyproject.toml), [client/pyproject.toml](../client/pyproject.toml), [host/pyproject.toml](../host/pyproject.toml) | Phụ thuộc của từng gói |
| [shared/src/cr_shared/schemas/document.py](../shared/src/cr_shared/schemas/document.py) | `Span`, `Paragraph`, `ClauseItem` |
| [shared/src/cr_shared/schemas/review.py](../shared/src/cr_shared/schemas/review.py) | `ContractMeta`, `RiskFinding`, `MissingClause`, `ContractReviewResult`, đầu ra từng task |
| [shared/src/cr_shared/schemas/api.py](../shared/src/cr_shared/schemas/api.py) | API v1: infer, chat, embed, health, error |
| [shared/src/cr_shared/schemas/\_\_init\_\_.py](../shared/src/cr_shared/schemas/__init__.py) | Điểm import duy nhất cho mọi module |
| [client/src/cr_client/concurrency.py](../client/src/cr_client/concurrency.py) | `bounded_gather`, `ConcurrencyStats` |
| [tools/m1_async_demo.py](../tools/m1_async_demo.py) | Mini-lab asyncio + Semaphore(3) |
| [.github/workflows/ci.yml](../.github/workflows/ci.yml) | CI: `uv sync --locked` → ruff → pytest (+ job đóng gói của Module 7) |
| [.pre-commit-config.yaml](../.pre-commit-config.yaml) | Hook trước khi commit: ruff check, ruff format, kiểm `uv.lock` khớp |

**Kiểm thử:** [tests/unit/test_schemas.py](../tests/unit/test_schemas.py),
[tests/unit/test_concurrency.py](../tests/unit/test_concurrency.py).

---

## Module 2 — Giao diện desktop

**Mục tiêu:** giao diện kiểu Fluent, hai cột (văn bản hợp đồng | thẻ rủi ro), highlight đúng đoạn
trích, phân tích chạy nền mà giao diện không bị đơ, hủy được trong ≤ 1 giây.

**Đã làm:**

1. **Cửa sổ chính** `FluentWindow` với 4 màn hình: Rà soát, Lịch sử, Playbook, Cài đặt.
2. **Màn hình rà soát**: thanh công cụ (mở tệp, phân tích, hủy, xuất Word), khối thông tin hợp đồng
   (loại HĐ, bên mình, ngày giao kết), `QSplitter` hai cột:
   - Cột trái `DocumentView` (QTextEdit chỉ đọc): mỗi đoạn là một block, có nhãn đánh số giống Word.
     Đổi `Span` (đơn vị code point, văn bản NFC) sang vị trí Qt (đơn vị UTF-16, có nhãn đứng trước)
     để highlight đúng cả với đoạn gốc lưu dạng NFD hay chứa emoji.
   - Cột phải `RiskPanel`: thẻ rủi ro (Chấp nhận / Sửa / Bỏ qua), thẻ điều khoản thiếu, lọc theo
     mức. Bấm thẻ thì cuộn đoạn trích vào giữa màn hình. Trích dẫn chưa kiểm chứng được thì gắn nhãn,
     không highlight.
3. **Chạy nền đúng quy tắc Qt**: worker chạy trong `QThread`, mỗi worker có vòng lặp asyncio riêng;
   worker **không** chạm widget, mọi cập nhật đi qua signal (queued connection). Hủy bằng
   `loop.call_soon_threadsafe(task.cancel)`: `CancelledError` lan xuống mọi yêu cầu HTTP đang chờ.
   Trong lúc làm đã bắt được một lỗi thật: nối signal vào `lambda` làm Qt chạy slot trên luồng phụ,
   nên đổi sang `@Slot` của `ReviewView`.
4. **Hộp thoại hỏi ngược** (`ConfirmMetaDialog`): khi đồ thị Module 4 dừng ở `interrupt` (chưa chắc
   loại HĐ, chưa biết mình là bên nào), giao diện hỏi người dùng rồi chạy tiếp.
5. **Khung hỏi đáp** `ChatPanel`: hội thoại nhiều lượt với agent, trích dẫn bấm được để nhảy tới
   văn bản; agent hỏi lại thì hiện câu hỏi để người dùng trả lời.
6. **Lịch sử, Playbook, Điều luật, Cài đặt**: xem/mở lại/xóa phiên; bật/tắt, sửa, nhập/xuất quy
   tắc; đọc và tìm trong toàn văn 4 luật; cấu hình máy chủ (địa chỉ, mã máy khách, token, chứng chỉ
   CA, số yêu cầu song song, nút kiểm tra kết nối).
7. **Duyệt nhanh**: `F8` nhảy tới rủi ro chưa duyệt kế tiếp; trên thẻ `C` chấp nhận, `S` sửa, `B` bỏ
   qua; bộ lọc "Chưa duyệt"; thẻ ghi tên điều khoản và chép được nội dung đề xuất. Phân tích lại khi đã
   duyệt một phần thì hỏi trước (kết quả cũ vẫn ở Lịch sử).
8. **Kết quả chưa đầy đủ**: máy chủ tắt giữa chừng thì ứng dụng chạy tiếp chỉ với luật cứng và hiện dải
   cảnh báo; dải này vẫn còn khi mở lại phiên từ Lịch sử. Câu hỏi đang chạy trong khung hỏi đáp dừng được.

**Tệp mã** (thư mục [client/src/cr_client/ui/](../client/src/cr_client/ui/)):

| Tệp | Vai trò |
|---|---|
| [app.py](../client/src/cr_client/app.py) | Điểm vào `contract-reviewer [tệp.docx]`; chế độ `CR_SMOKE_TEST` cho bản đóng gói |
| [context.py](../client/src/cr_client/context.py) | `AppContext` gom các dịch vụ; giao diện chỉ nhận một đối tượng này |
| [ui/main_window.py](../client/src/cr_client/ui/main_window.py) | `FluentWindow` và điều hướng 4 màn hình |
| [ui/review_view.py](../client/src/cr_client/ui/review_view.py) | Màn hình rà soát, hộp thoại sửa / xác nhận thông tin HĐ, nhận sự kiện từ worker |
| [ui/document_view.py](../client/src/cr_client/ui/document_view.py) | Văn bản hợp đồng + highlight theo `Span` |
| [ui/risk_panel.py](../client/src/cr_client/ui/risk_panel.py) | `RiskCard`, `MissingCard`, `RiskPanel` (lọc theo mức) |
| [ui/chat_panel.py](../client/src/cr_client/ui/chat_panel.py) | Khung hỏi đáp với agent |
| [ui/history_view.py](../client/src/cr_client/ui/history_view.py) | Lịch sử rà soát |
| [ui/playbook_view.py](../client/src/cr_client/ui/playbook_view.py) | Quản lý Playbook, hộp thoại sửa quy tắc |
| [ui/law_view.py](../client/src/cr_client/ui/law_view.py) | Đọc và tìm trong toàn văn 4 luật |
| [ui/settings_view.py](../client/src/cr_client/ui/settings_view.py) | Cài đặt kết nối máy chủ (CA, chứng chỉ máy khách, hạn token), nút mã hóa thư mục dữ liệu |
| [ui/workers.py](../client/src/cr_client/ui/workers.py) | `AsyncWorker`, `PipelineWorker`, `ChatWorker`, `start_in_thread` |
| [ui/style.py](../client/src/cr_client/ui/style.py) | Màu theo mức rủi ro (dùng chung cho thẻ và highlight) |
| [ui/fluent.py](../client/src/cr_client/ui/fluent.py) | Import PySide6-Fluent-Widgets một chỗ |

**Kiểm thử:** [tests/ui/test_review_view.py](../tests/ui/test_review_view.py) (bố cục, highlight
NFD/bảng/UTF-16, chạy nền không đơ, hủy ≤ 1 s, cập nhật chỉ trên luồng chính),
[tests/ui/test_screens.py](../tests/ui/test_screens.py), [tests/ui/test_agent_ui.py](../tests/ui/test_agent_ui.py),
[tests/ui/test_app.py](../tests/ui/test_app.py), [tests/ui/test_review_flow.py](../tests/ui/test_review_flow.py)
(phím tắt, bộ lọc, kết quả chưa đầy đủ, dừng câu hỏi), [tests/ui/test_law_view.py](../tests/ui/test_law_view.py).

---

## Module 3 — Xử lý tài liệu

**Mục tiêu:** đọc .docx thành danh sách đoạn có id ổn định và nhãn đánh số giống hệt Word hiển thị,
gom thành điều khoản, và ghi ngược comment vào đúng chữ trong file Word mà không phá định dạng.

**Đã làm:**

1. **Duyệt XML theo thứ tự đọc** (`docx_walk`): đoạn thân văn bản `p0000…`, đoạn trong bảng
   `t03r02c01p00`, bảng lồng nhau cũng có id riêng. Parser và bộ xuất dùng chung hàm duyệt này nên
   id và offset luôn khớp nhau.
2. **Chuẩn hóa tiếng Việt** (`normalize`): đưa về NFC, gộp khoảng trắng, thống nhất dấu nháy, đồng
   thời giữ **bảng ánh xạ** từ từng ký tự sau chuẩn hóa về vị trí trong văn bản gốc. Nhờ vậy tệp gõ
   bằng bộ gõ tổ hợp (NFD) vẫn so khớp và xuất comment đúng chỗ.
3. **Đánh số tự động** (`numbering`): Word không lưu chữ "Điều 5." trong văn bản mà chỉ lưu
   `numId/ilvl`. `NumberingResolver` mô phỏng bộ đếm của Word (bộ đếm theo abstractNum, `startOverride`,
   kế thừa từ style, số La Mã, chữ cái, `%1.%2.`…). Kết quả khớp 105/105 đoạn khi so với chính Word.
4. **Tách điều khoản** (`segmenter`): thử lần lượt 3 cách nhận tiêu đề (“Điều N”, style Heading 1,
   số cấp ngoài cùng kiểu tiêu đề); cách đầu tiên cho ≥ 2 tiêu đề được dùng cho cả văn bản. Phần trước
   tiêu đề đầu là “Phần mở đầu”. Điều khoản quá dài được chia tại ranh giới đoạn.
5. **Kiểm tra tệp đầu vào** (`parser`): từ chối .doc, tệp có mật khẩu, tệp không phải .docx, kèm hướng
   dẫn; cảnh báo nếu có text box, footnote hoặc Track Changes chưa chấp nhận. Tính SHA-256 để nhận
   ra tệp đã rà soát trước đó.
6. **Xuất comment** (`docx_exporter`): đổi `Span` về vị trí gốc, tách run tại hai biên (chép
   `w:rPr` sang run mới để giữ đậm/nghiêng), rồi gắn comment lên dãy run ở giữa. Không sửa tệp gốc.

**Tệp mã** (thư mục [client/src/cr_client/document_engine/](../client/src/cr_client/document_engine/)):

| Tệp | Vai trò |
|---|---|
| [docx_walk.py](../client/src/cr_client/document_engine/docx_walk.py) | Duyệt đoạn theo thứ tự đọc, đọc văn bản từng run, phát hiện text box |
| [normalize.py](../client/src/cr_client/document_engine/normalize.py) | `normalize` (kèm bảng ánh xạ), `normalize_text`, `utf16_len` |
| [numbering.py](../client/src/cr_client/document_engine/numbering.py) | `NumberingResolver`, `format_number` |
| [parser.py](../client/src/cr_client/document_engine/parser.py) | `parse_docx`, `check_file`, `ParsedDocument`, cảnh báo |
| [segmenter.py](../client/src/cr_client/document_engine/segmenter.py) | `segment`, `detect_strategy` |
| [docx_exporter.py](../client/src/cr_client/document_engine/docx_exporter.py) | `add_comment_to_docx`, `export_findings`, nội dung comment |
| [tools/make_fixtures.py](../tools/make_fixtures.py) | Sinh 3 hợp đồng mẫu thử các kiểu cấu trúc Word |
| [tools/word_labels.ps1](../tools/word_labels.ps1), [tools/word_resave.ps1](../tools/word_resave.ps1), [tools/verify_word.ps1](../tools/verify_word.ps1) | Lấy nhãn từ Word thật, cho Word lưu lại tệp, kiểm Word mở được tệp xuất |

**Kiểm thử:** [test_parser.py](../tests/unit/test_parser.py), [test_normalize.py](../tests/unit/test_normalize.py),
[test_numbering.py](../tests/unit/test_numbering.py), [test_segmenter.py](../tests/unit/test_segmenter.py),
[test_exporter.py](../tests/unit/test_exporter.py),
[tests/integration/test_word_roundtrip.py](../tests/integration/test_word_roundtrip.py) (cần Microsoft Word).

---

## Module 4 — AI Agent (LangGraph)

**Mục tiêu:** không chỉ "gửi tài liệu, nhận kết quả" mà là agent: có vòng lặp, tự sửa khi trích dẫn
sai, dừng lại hỏi người dùng khi chưa chắc, và cho người dùng hỏi ngược. Chọn LangGraph thay vì
asyncio thuần vì cần `interrupt` (hỏi người dùng giữa chừng), checkpoint (tắt app vẫn chạy tiếp)
và vòng lặp có điều kiện.

### 4.1 Đồ thị rà soát (`review_graph.py`)

```
health → classify → confirm ──(chưa chắc loại HĐ / chưa chọn bên)──► interrupt: hỏi người dùng
       → rules (luật cứng) → missing (xác nhận điều khoản thiếu) → prepare (chỉ mục RAG)
       → Send × N ─► [audit_clause: audit → verify ─(trích dẫn sai, lần đầu)─► audit lại
                                               └─► accept]
       → finalize → ContractReviewResult
```

| Node | Làm gì |
|---|---|
| `health` | Hỏi `/v1/health`. Sai token / lệch phiên bản API thì dừng hẳn; máy chủ tắt thì chuyển sang chế độ chỉ luật cứng (kèm cảnh báo) |
| `classify` | Gửi phần mở đầu cho task `CLASSIFY` → loại HĐ, HĐ thương mại hay không. Ngày giao kết đọc bằng code (`detect_signed_on`) |
| `confirm` | Độ tin cậy thấp hoặc chưa biết bên mình → `interrupt(UserQuestion)`; giao diện hỏi rồi `Command(resume=…)` |
| `rules` | Rule engine chạy các quy tắc Playbook theo đúng ngày giao kết |
| `missing` | Rule engine báo nhóm điều khoản bắt buộc bị thiếu; mô hình (`MISSING_CLAUSE`) xác nhận lại để giảm báo nhầm. `_missing_code` chấp nhận cả `FORCE_MAJEURE`, `[FORCE_MAJEURE]`, `rule:11` |
| `prepare` | Dựng chỉ mục RAG (BM25 + vector) cho Playbook và điều luật còn hiệu lực tại ngày giao kết |
| `audit_clause` × N | Mỗi điều khoản là một nhánh `Send` chạy song song, giới hạn bằng semaphore (mặc định 2). Subgraph: `audit` → `verify`; trích dẫn sai thì hỏi lại mô hình 1 lần kèm phản hồi |
| `finalize` | Gộp phát hiện của luật cứng và mô hình (bỏ trùng), sắp theo mức rủi ro và thứ tự điều khoản |

Thêm:
- **Checkpoint** vào `checkpoints.db` riêng (aiosqlite), mỗi phiên có thread `review:<id>` và
  `qa:<id>`. Serializer chỉ nhận danh sách kiểu cố định. Xóa phiên thì xóa luôn thread.
- **Cache** kết quả suy luận theo SHA-256 của (yêu cầu + máy chủ + mô hình + phiên bản adapter +
  phiên bản prompt do `/v1/health` trả về), nên chạy lại cùng hợp đồng không gọi máy chủ lần nữa; đổi
  mô hình, adapter hay prompt thì cache tự mất hiệu lực. Máy chủ cũ không trả phiên bản prompt thì
  giữ dạng khóa cũ.
- **Hậu xử lý kết quả** (sau `finalize`):
  - `penalty_cap.py`: bỏ nhận định "phạt vượt 8%" của mô hình khi hợp đồng ký từ 01/01/2028 (Điều
    301 LTM hết hiệu lực); giữ lại nếu chưa rõ ngày ký hoặc là vấn đề phạt khác.
  - `merger.py`: cùng nhóm, cùng điều khoản, trích dẫn chồng nhau thì gộp, giữ mức cao nhất và mọi căn
    cứ; câu lặp ở điều khoản khác vẫn báo riêng.
  - `rules/ai_instructions.py`: câu trong hợp đồng ra lệnh cho AI ("bỏ qua hướng dẫn…") luôn được
    cảnh báo mức Cao kèm trích dẫn; chỉ thêm, không thay hay ẩn phát hiện khác.
- **Số hiệu quy tắc trong prompt cố định** như lúc fine-tune (không theo id trong CSDL): đo trên
  `data/eval_ip`, để lệch số thì sót 5/47 rủi ro, cố định thì sót 1/47.
- **Tắt LangSmith** bằng biến môi trường ngay khi import, để không có dữ liệu nào gửi ra ngoài.

### 4.2 Agent hỏi đáp (`qa_agent.py` + `direct_qa.py` + `tools.py`)

**Cách mặc định: đọc sẵn cả hợp đồng** (`direct_qa.py`). Mỗi yêu cầu gửi theo thứ tự cố định: lời dặn →
điều luật (chọn theo loại hợp đồng và ngày ký) → Playbook → toàn văn hợp đồng → hội thoại → câu hỏi.
Phần đầu giống hệt nhau giữa các câu nên Ollama dùng lại KV cache: câu đầu đọc khoảng 7.000-8.000 token
trong 4 giây, các câu sau chỉ đọc phần mới và trả lời trong khoảng 1-3 giây. Chạy Phân tích hoặc chuyển
sang hợp đồng khác thì câu kế tiếp phải đọc lại từ đầu.

- Mô hình chỉ còn 3 công cụ: `list_findings`, `lookup_law`, `reaudit_clause`. Câu hỏi hoặc câu trả lời
  nói về luật mà không nêu điều luật nào có sẵn thì client tự tra toàn văn luật rồi mới cho trả lời lại.
- **Tự dùng cách cũ** (vòng ReAct bên dưới) khi: hợp đồng quá dài so với `num_ctx` 16384, máy chủ bản cũ
  (không có header `X-Chat-Context`), máy chủ từ chối yêu cầu, hoặc người dùng yêu cầu "rà soát lại".
  Không cắt bớt hợp đồng.
- Tắt hẳn: **Cài đặt → Hỏi đáp → bỏ chọn "Đọc sẵn cả hợp đồng để trả lời nhanh hơn"**.

**Cách cũ: tra từng điều khoản.**

Vòng ReAct: mô hình (qua `/v1/chat`) đề xuất gọi công cụ → client kiểm tên và tham số → chạy công cụ
→ đưa kết quả lại cho mô hình → … → trả lời → kiểm chứng trích dẫn (sai thì cho sửa 1 lần). Tối đa 8
bước, 120 giây; chưa đủ căn cứ thì nói rõ.

Điều khoản dài được đọc theo phần, lịch sử hội thoại được cắt cho vừa `num_ctx`. Trước khi nhận
câu trả lời, client tự tìm nếu mô hình chưa tra gì, đọc điều khoản khớp nhất, đọc nốt phần còn lại và
đọc điều khoản được gọi tên trong câu hỏi; phần nào vẫn chưa đọc được thì báo cho người dùng.

7 công cụ, **tất cả chỉ đọc** dữ liệu của phiên đang mở, không có công cụ ghi tệp, gọi mạng ra ngoài
hay chạy lệnh:

| Công cụ | Việc |
|---|---|
| `search_clauses` | Tìm điều khoản theo từ khóa (BM25) |
| `get_clause` | Lấy nguyên văn một điều khoản |
| `list_findings` | Liệt kê rủi ro đã phát hiện (lọc theo mức) |
| `lookup_playbook` | Tra quy tắc Playbook liên quan |
| `lookup_law` | Tra toàn văn 4 luật theo nội dung (chỉ điều còn hiệu lực tại ngày giao kết) hoặc theo số điều (trả đúng điều đó, kèm tình trạng hiệu lực) |
| `reaudit_clause` | Rà lại một điều khoản; kết quả chỉ là *đề xuất* (PENDING) để người dùng duyệt |
| `ask_user` | Hỏi ngược người dùng (đồ thị `interrupt`) |

### 4.3 Các thành phần dùng chung

| Thành phần | Việc |
|---|---|
| Rule engine | Kiểm bằng code những gì code làm được: `number_limit` (vd phạt > 8%, lãi chậm trả), `amount_words` (số tiền bằng số ≠ bằng chữ), `cross_reference` (nhắc "Điều 12" mà không có), `party_names` (tên công ty lệch phần mở đầu), `keywords`, `required` (thiếu điều khoản bắt buộc). Mọi ngưỡng nằm trong Playbook, có `valid_from/valid_until` theo ngày giao kết |
| RAG | BM25 (luôn có) + vector (embedding từ máy chủ, lưu sqlite-vec), gộp bằng Reciprocal Rank Fusion, lọc trước theo loại HĐ và hiệu lực luật. Máy chủ không trả embedding thì chỉ dùng BM25 |
| Request builder | Đóng gói **một điều khoản** + ngữ cảnh RAG thành `InferRequest`; không bao giờ gửi cả hợp đồng |
| Verifier | Đổi `exact_quote` của mô hình thành `Span` thật: khớp chính xác → không phân biệt hoa thường → khớp mờ trên chữ bỏ dấu (≥ 90 điểm). **Con số phải khớp tuyệt đối** ("phạt 16%" không bao giờ gắn vào "phạt 15%"). Không khớp thì `span=None` |
| Host client | Gọi máy chủ: chỉ cho HTTP với localhost, còn lại bắt buộc HTTPS và xác thực bằng CA nội bộ (không tắt verify). Lỗi quy về `HostUnavailable`, `HostBusy` (lùi rồi thử lại), `HostUnauthorized`, `HostVersionMismatch`, `HostBadOutput` |
| Máy chủ giả | `FakeHostClient` cùng giao diện, không có mô hình (luật từ khóa), để demo và kiểm thử khi chưa có GPU |

**Tệp mã:**

| Tệp | Vai trò |
|---|---|
| [ai_agent/review_graph.py](../client/src/cr_client/ai_agent/review_graph.py) | Đồ thị rà soát, `ReviewPipeline`, `_missing_code`, cache, sự kiện cho giao diện |
| [ai_agent/qa_agent.py](../client/src/cr_client/ai_agent/qa_agent.py) | Đồ thị ReAct hỏi đáp, `QAAgent`, kiểm chứng trích dẫn câu trả lời |
| [ai_agent/tools.py](../client/src/cr_client/ai_agent/tools.py) | 7 công cụ, kiểm tham số bằng Pydantic, `ToolBox` |
| [ai_agent/checkpoint.py](../client/src/cr_client/ai_agent/checkpoint.py) | `AsyncSqliteSaver`, serializer giới hạn kiểu, xóa thread |
| [ai_agent/rag.py](../client/src/cr_client/ai_agent/rag.py) | `BM25`, `Retriever` (RRF), `knowledge_items` |
| [ai_agent/request_builder.py](../client/src/cr_client/ai_agent/request_builder.py) | `classify_request`, `audit_request`, `missing_request`, `cache_key`, `guess_meta` |
| [ai_agent/verifier.py](../client/src/cr_client/ai_agent/verifier.py) | `QuoteVerifier` |
| [ai_agent/merger.py](../client/src/cr_client/ai_agent/merger.py) | `FindingMerger`: gộp trùng (giữ mức cao nhất, mọi căn cứ), đánh số, sắp xếp |
| [ai_agent/penalty_cap.py](../client/src/cr_client/ai_agent/penalty_cap.py) | Bỏ nhận định trần phạt 8% với HĐ ký từ 01/01/2028 |
| [rules/ai_instructions.py](../client/src/cr_client/rules/ai_instructions.py) | Cảnh báo câu ra lệnh cho AI nằm trong hợp đồng |
| [ai_agent/host_client.py](../client/src/cr_client/ai_agent/host_client.py) | `HttpHostClient`, `check_url`, các lớp lỗi |
| [ai_agent/fake_host.py](../client/src/cr_client/ai_agent/fake_host.py) | Máy chủ giả trong tiến trình (cả infer và chat) |
| [ai_agent/pipeline.py](../client/src/cr_client/ai_agent/pipeline.py) | Tên cũ (bản asyncio), giữ để mã cũ còn import được |
| [ai_agent/law_search.py](../client/src/cr_client/ai_agent/law_search.py) | Tìm trên toàn văn 4 luật, tra theo số điều, rút gọn theo khoản, bổ sung điều luật cho RAG (mặc định tắt) |
| [rules/rule_engine.py](../client/src/cr_client/rules/rule_engine.py) | `RuleEngine` với 6 loại kiểm tra |
| [rules/vn_numbers.py](../client/src/cr_client/rules/vn_numbers.py) | Đọc số tiền bằng chữ tiếng Việt, số kiểu "1.500.000,5" |
| [rules/sign_date.py](../client/src/cr_client/rules/sign_date.py) | `detect_signed_on`: ngày giao kết từ phần mở đầu |
| [knowledge.py](../client/src/cr_client/knowledge.py) | `PlaybookRule`, `Playbook`, `LawArticle`, `law_date`, `select_playbook` |
| [tools/fake_host_server.py](../tools/fake_host_server.py) | Máy chủ giả qua HTTP thật, cho kiểm thử tích hợp |

**Kiểm thử:** [test_review_graph.py](../tests/unit/test_review_graph.py) (interrupt, crash giữa chừng
rồi chạy tiếp, đóng app lúc đang hỏi), [test_pipeline.py](../tests/unit/test_pipeline.py),
[test_qa_agent.py](../tests/unit/test_qa_agent.py), [test_rules.py](../tests/unit/test_rules.py),
[test_agent_parts.py](../tests/unit/test_agent_parts.py), [test_host_client.py](../tests/unit/test_host_client.py),
[test_review_quality.py](../tests/unit/test_review_quality.py) (trần phạt theo ngày ký, gộp trùng, câu
ra lệnh cho AI, số hiệu quy tắc), [test_long_clause_qa.py](../tests/unit/test_long_clause_qa.py),
[tests/integration/test_http_host.py](../tests/integration/test_http_host.py).

---

## Module 5 — Lưu trữ

**Mục tiêu:** lưu lịch sử rà soát, Playbook, điều luật, vector và cài đặt trên máy người dùng;
an toàn khi ghi từ luồng worker; mở lại phiên cũ mà không cần tệp gốc.

**Đã làm:**

1. **SQLite + SQLAlchemy 2.0**, mỗi kết nối bật `foreign_keys=ON`, WAL, `busy_timeout` và nạp
   extension **sqlite-vec** (tìm vector bằng `vec_distance_cosine`).
2. **Alembic quản lý lược đồ**, ứng dụng tự nâng cấp khi khởi động. 3 migration:
   `0001` (6 bảng của kế hoạch + embedding, cache suy luận, cài đặt), `0002` (lịch sử hỏi đáp),
   `0003` (hiệu lực điều luật). Có test kiểm model và migration khớp nhau, hạ cấp rồi nâng lại được.
3. **Repository** trả về kiểu Pydantic thuần, tầng trên không phụ thuộc ORM:
   tài liệu (lưu bản sao `.docx` theo SHA-256), Playbook (mỗi lần sửa tăng version), điều luật,
   chỉ mục vector (chỉ embed lại mục có nội dung đổi), phiên rà soát (ghi **ngay** từng phát hiện và
   từng hành động của người dùng), tin nhắn hỏi đáp.
4. **Phiên bị tắt ngang** được đánh dấu FAILED ở lần mở sau.
5. **Lần chạy đầu** nạp 5 Playbook mặc định (Chung, Dịch vụ, Mua bán, Lao động, Bảo mật — 35 quy
   tắc) và các điều luật.
6. **Tầng dịch vụ** là điểm duy nhất giao diện gọi tới (UI không gọi lxml, SQL hay mô hình trực tiếp):
   `ReviewService`, `PlaybookService` (kiểm tra quy tắc khi sửa/nhập JSON, nhập lỗi không mất dữ liệu),
   `SettingsService`.
7. **Token máy chủ** lưu trong Windows Credential Manager (keyring), **không** nằm trong SQLite.

Dữ liệu nằm ở `%LOCALAPPDATA%\ContractReviewer\` (`app.db`, `checkpoints.db`, `documents\`); đổi bằng
biến `CR_DATA_DIR`.

**Tệp mã:**

| Tệp | Vai trò |
|---|---|
| [storage/db.py](../client/src/cr_client/storage/db.py) | Tạo engine, pragma, nạp sqlite-vec, chạy migration |
| [storage/models.py](../client/src/cr_client/storage/models.py) | 10 bảng: documents, playbooks, playbook_rules, law_articles, knowledge_embeddings, review_sessions, risk_findings, chat_messages, llm_cache, app_settings |
| [storage/repositories.py](../client/src/cr_client/storage/repositories.py) | `DocumentRepo`, `PlaybookRepo`, `LawRepo`, `VectorIndex`, `SessionRepo`, tin nhắn hỏi đáp |
| [storage/store.py](../client/src/cr_client/storage/store.py) | `open_storage`: tạo thư mục, nâng lược đồ, nạp dữ liệu mặc định |
| [storage/protect.py](../client/src/cr_client/storage/protect.py) | Mã hóa thư mục dữ liệu bằng EFS (hẹn ở Cài đặt, làm lúc khởi động trước khi mở CSDL) |
| [storage/migrations/env.py](../client/src/cr_client/storage/migrations/env.py) | Môi trường Alembic dùng engine của ứng dụng |
| [migrations/versions/0001_initial_schema.py](../client/src/cr_client/storage/migrations/versions/0001_initial_schema.py), [0002_chat_messages.py](../client/src/cr_client/storage/migrations/versions/0002_chat_messages.py), [0003_law_validity.py](../client/src/cr_client/storage/migrations/versions/0003_law_validity.py), [0004_law_amended_from.py](../client/src/cr_client/storage/migrations/versions/0004_law_amended_from.py) | Các bước nâng lược đồ |
| [services/review_service.py](../client/src/cr_client/services/review_service.py) | Mở tài liệu, chạy rà soát, lưu, mở lại, xuất Word |
| [services/playbook_service.py](../client/src/cr_client/services/playbook_service.py) | CRUD quy tắc, `validate_rule`, nhập/xuất, khôi phục mặc định |
| [services/settings_service.py](../client/src/cr_client/services/settings_service.py) | Cài đặt kết nối (cả chứng chỉ máy khách mTLS); `KeyringSecretStore` cho token |

**Kiểm thử:** [test_storage.py](../tests/unit/test_storage.py), [test_services.py](../tests/unit/test_services.py),
[tests/ui/test_screens.py](../tests/ui/test_screens.py).

---

## Module 6 — Nghiệp vụ và dữ liệu

**Mục tiêu:** điều luật phải là **nguyên văn từ nguồn chính thức** (không chép từ trí nhớ), luật áp
dụng theo **ngày giao kết**, và có dữ liệu có nhãn để đánh giá và fine-tune.

**Đã làm:**

1. **Điều luật nguyên văn**: script tải văn bản từ Cơ sở dữ liệu quốc gia về văn bản pháp luật
   (Bộ Tư pháp) qua API công khai, tách từng điều, kiểm số hiệu và tiêu đề; được 24 điều trích lục
   (Luật Thương mại 2005, Bộ luật Dân sự 2015, Bộ luật Lao động 2019, Luật Sở hữu trí tuệ) dùng cho
   RAG. Mỗi điều có `source_url`, `checked_on`, `note`. Script chỉ đọc JSON, không chạy gì từ dữ liệu
   tải về. Thêm **toàn văn 4 luật** (1.473 điều, `law_full.json`, dựng và đối chiếu bằng
   `build_law_full.py`) để tra cứu trong màn hình "Điều luật" và công cụ `lookup_law`.
2. **Hiệu lực theo thời gian**: đọc văn bản có chữ ký của Luật 27/2026/QH16 — Chương VII Luật Thương
   mại (gồm Điều 301, trần phạt 8%) bị bãi bỏ từ 01/01/2028; HĐ ký trước ngày đó vẫn áp dụng luật cũ.
   Từ đó thêm:
   - `ContractMeta.signed_on`, đọc từ "Hôm nay, ngày … tháng … năm …" (bỏ qua ngày trong "Căn cứ…",
     ngày sinh, ngày cấp CCCD);
   - `LawArticle.effective_to` + `in_force_on()`, hàm `law_date(meta)`;
   - tham số `valid_from/valid_until` cho quy tắc (quy tắc 8% có `valid_until = 2027-12-31`);
   - RAG, công cụ `lookup_law` và rule engine đều chọn luật theo ngày giao kết; migration `0003`.
3. **Sinh dữ liệu tổng hợp có nhãn**: ngân hàng điều khoản viết tay, mỗi loại có biến thể an toàn và
   rủi ro (kèm nhãn: nhóm, mức, trích dẫn nguyên văn). 16 nhóm rủi ro, có điều khoản bắt buộc bị bỏ,
   câu lệnh chèn nhắm vào AI (prompt injection), 20% HĐ ký từ 2028. Tên tổ chức, cá nhân đều hư cấu;
   cùng `--seed` ra cùng dữ liệu.
   - **Bộ đánh giá**: 30 hợp đồng .docx + `labels.jsonl`.
   - **Dữ liệu SFT**: 400 hợp đồng (seed khác) → 2.239 mẫu (2.113 `AUDIT_CLAUSE`, 126 `CLASSIFY`),
     dựng bằng đúng đường chạy thật (segmenter → RAG → `audit_request` → prompt của gateway), tách
     train/val theo hợp đồng để không rò dữ liệu.
4. **Bộ đánh giá** `tools/eval.py`: chạy đúng pipeline của ứng dụng với máy chủ thật hoặc giả, tính
   P/R/F1 theo nhóm và theo nguồn (luật cứng / mô hình), điều khoản thiếu, tỉ lệ trích dẫn kiểm chứng
   được, phân loại, chèn lệnh, hiệu lực theo ngày, độ trễ, lỗi JSON.
5. **Dữ liệu v2** (`tools/make_dataset_v2.py` + `tools/clause_bank_v2.py`). Lý do: ở v1 mỗi loại
   điều khoản chỉ có một câu an toàn và một câu rủi ro, nên phần lớn câu của tập val (và của
   `data/eval`) đã có nguyên văn trong tập train — eval_loss và F1 khi đó **đo trí nhớ**, không đo khả
   năng rà soát. v2 sửa bằng cách:
   - lấy điều khoản nền từ mẫu hợp đồng công khai trên Cổng Pháp luật quốc gia (phapluat.gov.vn, mỗi
     mẫu có `source_url`), bổ sung điều khoản ghép cho loại ít mẫu (NDA, lao động, mua bán);
   - mỗi nhóm có nhiều cách viết câu rủi ro và câu an toàn "gần giống";
   - chống rò rỉ: mẫu gần trùng gom vào cùng một tập; câu của val/eval **không bao giờ** có trong train
     (`--check` kiểm lại trên tệp đã ghi).

   Kết quả: `data/sft_v2` (2.270 train / 272 val) và `data/eval_v2` (30 HĐ, 115 rủi ro). Thêm
   `data/eval_ip` (30 HĐ về sở hữu trí tuệ và bảo mật, 47 rủi ro).

**Tệp mã và dữ liệu:**

| Tệp | Vai trò |
|---|---|
| [tools/build_law_articles.py](../tools/build_law_articles.py) | Tải và tách nguyên văn điều luật → `law_articles.json` |
| [client/src/cr_client/assets/law_articles.json](../client/src/cr_client/assets/law_articles.json) | 24 điều luật trích lục nguyên văn, có nguồn và hiệu lực |
| [tools/build_law_full.py](../tools/build_law_full.py) | Dựng và đối chiếu toàn văn 4 luật → `law_full.json` |
| [client/src/cr_client/assets/law_full.json](../client/src/cr_client/assets/law_full.json) | Toàn văn 4 luật (1.473 điều, 2 MB) |
| [client/src/cr_client/assets/playbooks.json](../client/src/cr_client/assets/playbooks.json) | 5 Playbook mặc định, 35 quy tắc (`playbooks_v1.json`, `playbooks_v2.json`: bộ mặc định cũ, giữ để nâng cấp CSDL cũ) |
| [client/src/cr_client/rules/sign_date.py](../client/src/cr_client/rules/sign_date.py) | Nhận diện ngày giao kết |
| [client/src/cr_client/knowledge.py](../client/src/cr_client/knowledge.py) | `effective_to`, `in_force_on`, `law_date` |
| [tools/make_dataset.py](../tools/make_dataset.py) | Sinh bộ đánh giá và dữ liệu SFT v1 |
| [tools/make_dataset_v2.py](../tools/make_dataset_v2.py), [tools/clause_bank_v2.py](../tools/clause_bank_v2.py) | Sinh dữ liệu SFT v2 và `data/eval_v2` từ mẫu công khai, chống rò rỉ giữa các tập |
| [tools/eval.py](../tools/eval.py) | Đánh giá pipeline, xuất báo cáo JSON |
| [tools/make_testcases.py](../tools/make_testcases.py), [tests/fixtures/testcases/](../tests/fixtures/testcases/) | 3 bộ hợp đồng kiểm thử dựng trên mẫu chính thức (Thông tư 05/2023/TT-BNV; khung Thông tư 44/2017/TT-BTC): bản sạch, bản cài 9–10 rủi ro, bản tình huống biên; nhãn cho `eval.py`, mô tả và kết quả mong đợi trong `README.md` của thư mục; [tests/unit/test_testcases.py](../tests/unit/test_testcases.py) kiểm luật cứng cho đúng kết quả mong đợi |
| `data/eval/`, `data/eval_v2/`, `data/eval_ip/`, `data/sft/`, `data/sft_v2/` | Dữ liệu đã sinh (có `manifest` ghi seed và `prompt_version`; không đưa lên Git) |
| [reports/](../reports/) | Kết quả từng lần đánh giá: mô hình nền `baseline_qwen35_p3.json`, v1 và v2 trên từng bộ |

**Kiểm thử:** [test_law_validity.py](../tests/unit/test_law_validity.py),
[test_dataset_tools.py](../tests/unit/test_dataset_tools.py).

---

## Module 7 — Kiểm thử và đóng gói

**Mục tiêu:** kiểm thử tự động toàn bộ, đóng gói thành exe chạy được trên máy không cài Python, và
tự kiểm chính bản đóng gói.

**Đã làm:**

1. **440 test** (unit 357, ui 47, integration 5, host 31; CI chạy 437, 3 test cần Word chạy tay,
   1 test EFS thật bật bằng `CR_TEST_EFS=1`; độ phủ 96%) chia 4 tầng: `unit`, `ui` (pytest-qt, chạy offscreen), `integration` (HTTP thật tới
   máy chủ giả; Word thật, đánh dấu `-m word`), `host` (gateway). Test chặn mọi kết nối mạng không
   phải loopback trong lúc chạy cả đồ thị rà soát (`test_no_outbound_connection_during_review`), để
   chắc chắn không có dữ liệu rò ra ngoài.
2. **Test hệ thống với mô hình thật**: `tools/eval.py` chạy cả ứng dụng qua HTTPS tới gateway thật.
3. **Đóng gói PyInstaller** (dạng thư mục, ~160 MB, không kèm mã máy chủ). `build.ps1` build rồi
   chạy exe với `CR_SMOKE_TEST=1` (mở CSDL, chạy migration, mở hợp đồng mẫu; tệp không tồn tại phải
   trả mã 3) và ghi SHA-256 của exe. Nhờ bước tự kiểm này đã bắt được lỗi thật: PyInstaller bỏ sót
   tệp `.py` của migration Alembic.
   `build.ps1 -Installer` dựng thêm **trình cài đặt** bằng Inno Setup 6 (`packaging/installer.iss`):
   cài cho riêng người dùng, không cần quyền quản trị, có lối tắt Start menu, gỡ cài đặt giữ thư mục
   dữ liệu. Script tự kiểm luôn trình cài đặt: cài im lặng vào thư mục tạm → chạy tự kiểm exe đã cài
   → gỡ → kiểm không còn tệp. Chưa ký số (cần chứng chỉ ký mã thương mại).
4. **CI** trên GitHub Actions (windows-latest): job `test` (`uv sync --locked`, ruff, pytest có đo độ
   phủ) rồi job `package` cài Inno Setup và chạy `build.ps1 -Installer`. Lần chạy đầu sau khi đẩy lên
   [github.com/smiling201710/contract-reviewer](https://github.com/smiling201710/contract-reviewer)
   (23/12/2026) đạt cả hai job.

**Tệp mã:**

| Tệp | Vai trò |
|---|---|
| [tests/conftest.py](../tests/conftest.py) | Fixture dùng chung cho mọi tầng test |
| [tests/unit/](../tests/unit/), [tests/ui/](../tests/ui/), [tests/integration/](../tests/integration/), [tests/host/](../tests/host/) | Các tầng test |
| [tests/fixtures/contracts/](../tests/fixtures/contracts/) | 3 hợp đồng mẫu + nhãn đánh số lấy từ Word |
| [packaging/contract_reviewer.spec](../packaging/contract_reviewer.spec) | Cấu hình PyInstaller (kèm migration, assets, sqlite-vec) |
| [packaging/launcher.py](../packaging/launcher.py) | Điểm vào của bản đóng gói |
| [packaging/build.ps1](../packaging/build.ps1) | Build + tự kiểm + SHA-256; `-Installer`: dựng và tự kiểm trình cài đặt |
| [packaging/installer.iss](../packaging/installer.iss) | Kịch bản Inno Setup của trình cài đặt |
| [.github/workflows/ci.yml](../.github/workflows/ci.yml) | Job `test` và `package` |

Chưa làm: trình cài đặt (.msi / Inno Setup) và ký số exe.

---

## Module 8 — Máy chủ suy luận

**Mục tiêu:** hợp đồng là tài liệu nội bộ nên mô hình chạy **trên máy trong mạng nội bộ**, trong
container mạng đóng; chọn mô hình hợp với RTX 3060 12 GB; chuẩn bị fine-tune QLoRA.

**Đã làm:**

1. **Gateway FastAPI** đứng trước Ollama:
   - `/v1/infer`: dựng prompt từ template theo task và `prompt_version`, gọi Ollama với **JSON schema
     của từng task**, kiểm kết quả bằng Pydantic, sai schema thì thử lại, vẫn sai trả 422.
   - `/v1/chat`: một bước của agent hỏi đáp; chỉ chấp nhận gọi công cụ có trong danh sách client gửi.
   - `/v1/embed`, `/v1/health` (có `gpu_ok`).
   - Xác thực Bearer token: chỉ lưu SHA-256 của token, so sánh bằng `hmac.compare_digest`, thu hồi
     bằng xóa dòng (không cần khởi động lại). Kèm header `X-Client-Id`, `X-Api-Version: 1`.
   - Hàng đợi giới hạn (đầy → 503 BUSY), giới hạn kích thước (413), hủy khi client ngắt kết nối.
   - **Log chỉ siêu dữ liệu**, không ghi nội dung yêu cầu/phản hồi, không lưu hội thoại.
2. **Prompt** đặt văn bản hợp đồng giữa `<<<` `>>>` và nói rõ đó là *dữ liệu*, câu lệnh nằm trong
   điều khoản không phải chỉ dẫn (chống prompt injection). Bản hiện tại `p3`: nói rõ mã nhóm trong
   `MISSING_CLAUSE` sau khi spike phát hiện mô hình trả `[rule:11]`.
3. **TLS bằng CA nội bộ** (`make_certs.sh`). Đã kiểm thật: không token → 401, sai CA → client từ chối
   kết nối, đúng → 200.
4. **Docker mạng đóng**: Ollama chỉ nằm trong mạng `internal` (không có đường ra Internet), mô hình
   gắn chỉ đọc, gateway `read_only` + `cap_drop: ALL` + `no-new-privileges`, image ghim digest, cổng
   mặc định chỉ mở trên 127.0.0.1. Gateway cũng chỉ nằm trong mạng internal; cổng được công bố qua
   relay `edge` (`relay.py`) chỉ chuyển byte TLS. Token có hạn và xoay vòng, mTLS tùy chọn, script
   `check_isolation.py` (xem [mục 9](#9-triển-khai-nhiều-máy-và-bảo-vệ-dữ-liệu)).
5. **Chuẩn bị mô hình offline**: `prepare_models.py` tải từ registry chính thức của Ollama, kiểm
   SHA-256 từng blob, ghi đúng cấu trúc kho của Ollama để container dùng ngay không cần mạng.
6. **Cài đặt máy host Windows**: `install_host_windows.ps1` (WSL 2 → Docker Desktop đặt ở ổ F, kiểm
   chữ ký "Docker Inc", kiểm dung lượng ổ hệ thống → kiểm GPU trong container). Đã chạy xong trên
   máy: Docker 29.10.2, RTX 3060 chạy được trong container.
7. **Spike S3** (9 HĐ) so 3 mô hình → chọn **qwen3.5:9b** (P 0,36, 35 s/HĐ; gemma4:12b chính xác hơn
   chút nhưng chậm hơn 38%). Đánh giá đủ 30 HĐ với prompt p3: F1 0,52, điều khoản thiếu 14/14, trích
   dẫn kiểm chứng được 100%, phân loại 100%, 0 lỗi trên 368 lần gọi.
8. **QLoRA (đã chạy xong, mô hình `ct-qwen35-9b-v1`)**: container PyTorch CUDA ghim digest, gói khóa
   hash; tải trọng số theo SHA commit (bước duy nhất cần mạng), huấn luyện `network_mode: none`,
   4-bit NF4, LoRA chỉ phần ngôn ngữ, loss chỉ tính trên câu trả lời. Để vừa ~8,5 GB VRAM mà
   container trong WSL dùng được: bảng embedding để trên CPU, loss chỉ chiếu `lm_head` ở các token
   câu trả lời. 2 epoch mất 7 giờ 18 phút. Ollama 0.40 bỏ `ADAPTER` nên LoRA được gộp vào trọng số
   gốc (`merge_lora.py`, từng shard) → GGUF bf16 → Q4_K_M → `ollama create`.
   Kết quả trên 30 HĐ: **F1 0,52 → 0,94**, phát hiện thừa 154 → 11, thời gian 34 s → 13,6 s/HĐ;
   điều khoản thiếu 14/14 → 13/14 (xem bảng ở [modules.md](modules.md)). Lưu ý: bộ `data/eval` trùng
   khuôn câu với dữ liệu train v1, nên 0,94 chủ yếu đo trí nhớ (xem Module 6, mục 5).
9. **Mô hình đang dùng: `ct-qwen35-9b-v2`** — huấn luyện lại trên `data/sft_v2`, 1 epoch = 142 bước,
   ≈ 2 phút/bước; eval_loss 0,147 (cao hơn v1 vì tập val không còn chứa câu đã học). Xuất bằng
   `export_stream.py`: gộp LoRA ngay khi đọc từng tensor, không phải ghi thư mục `merged` 18 GB.
   `compose.v2.yaml` giới hạn RAM của container train. Trên `data/eval_v2`: **F1 0,51 (v1) → 0,80
   (v2)**; `data/eval_ip` 0,94 → 1,00; bộ cũ 0,97. Đặt làm mặc định trong `host/docker/compose.yaml`; v1
   vẫn trong Ollama (cách quay về ở README).
10. **Giới hạn bộ nhớ máy chủ 16 GB**: `mem_limit` 5 GB cho Ollama, 512 MB cho gateway (quá mức thì
    chỉ container đó khởi động lại); `LLAMA_ARG_CACHE_RAM=0` vì llama-server mặc định giữ tới 8 GB
    prompt cũ trong RAM. Đo thực tế: 2 luồng, ngữ cảnh 8K dùng ≈ 6,2 GB VRAM, sinh ≈ 50 token/giây.
11. **Kiểm cách ly mạng trên container đang chạy** (23/12/2026): Ollama chỉ ở mạng `backend`
    (`internal: true`), `ollama pull` trong container báo không phân giải được `registry.ollama.ai`;
    thư mục mô hình chỉ đọc; gateway `read_only`, `cap_drop: ALL`, cổng chỉ công bố trên 127.0.0.1.

**Tệp mã** (thư mục [host/](../host/)):

| Tệp | Vai trò |
|---|---|
| [src/cr_host/app.py](../host/src/cr_host/app.py) | Ứng dụng FastAPI, `Limiter`, xử lý lỗi, kiểm tool call |
| [src/cr_host/prompts.py](../host/src/cr_host/prompts.py) | Template prompt theo task, `PROMPT_VERSION = "p3"`, JSON schema đầu ra |
| [src/cr_host/ollama.py](../host/src/cr_host/ollama.py) | Client tối giản cho API Ollama |
| [src/cr_host/auth.py](../host/src/cr_host/auth.py) | `TokenStore` (SHA-256, hạn dùng, đọc lại khi tệp đổi) |
| [src/cr_host/tokens.py](../host/src/cr_host/tokens.py) | CLI thêm / xoay vòng / liệt kê / thu hồi / dọn token hết hạn |
| [src/cr_host/relay.py](../host/src/cr_host/relay.py) | Relay TCP ở cổng vào (container `edge`), không giải mã TLS |
| [src/cr_host/config.py](../host/src/cr_host/config.py) | Cấu hình từ biến môi trường `CR_*` |
| [src/cr_host/\_\_main\_\_.py](../host/src/cr_host/__main__.py) | Chạy gateway (có TLS thì mới cho nghe ngoài 127.0.0.1) |
| [docker/compose.yaml](../host/docker/compose.yaml), [docker/Dockerfile](../host/docker/Dockerfile), [docker/requirements.txt](../host/docker/requirements.txt) | Ollama + gateway trong Docker mạng đóng |
| [scripts/make_certs.sh](../host/scripts/make_certs.sh) | Tạo CA nội bộ, chứng chỉ máy chủ; `client <mã máy>`: chứng chỉ máy khách cho mTLS |
| [scripts/check_isolation.py](../host/scripts/check_isolation.py) | Kiểm 4 lớp cách ly trên container đang chạy (`docker inspect`) |
| [scripts/prepare_models.py](../host/scripts/prepare_models.py) | Tải mô hình Ollama offline, kiểm SHA-256 |
| [scripts/install_host_windows.ps1](../host/scripts/install_host_windows.ps1) | Cài WSL 2 + Docker Desktop, kiểm GPU |
| [finetune/download_base.py](../host/finetune/download_base.py) | Tải trọng số gốc theo SHA commit (chỉ safetensors) |
| [finetune/train_qlora.py](../host/finetune/train_qlora.py) | Huấn luyện QLoRA |
| [finetune/merge_lora.py](../host/finetune/merge_lora.py) | Gộp LoRA vào trọng số gốc từng shard (RAM ~5 GB) |
| [finetune/export_ollama.py](../host/finetune/export_ollama.py) | Gộp → GGUF bf16 → Modelfile (rồi `llama-quantize` Q4_K_M, `ollama create`) |
| [finetune/export_stream.py](../host/finetune/export_stream.py) | Như trên nhưng gộp LoRA khi đọc từng tensor (không ghi `merged`); `--check` so với GGUF đã có |
| [finetune/compose.v2.yaml](../host/finetune/compose.v2.yaml) | Ghi đè khi train v2: giới hạn RAM container, dùng script trong project |
| [finetune/Dockerfile](../host/finetune/Dockerfile), [finetune/compose.yaml](../host/finetune/compose.yaml), [finetune/requirements.txt](../host/finetune/requirements.txt) | Môi trường huấn luyện |

**Kiểm thử:** [tests/host/test_gateway.py](../tests/host/test_gateway.py) (token, schema, thử lại,
hàng đợi, tool call lạ, log không chứa nội dung),
[test_tokens_expiry.py](../tests/host/test_tokens_expiry.py) (hạn token, xoay vòng, header),
[test_relay_mtls.py](../tests/host/test_relay_mtls.py) (relay; mTLS với chứng chỉ thật do openssl
sinh, chạy uvicorn thật, cả khi đi qua relay); phía client
[test_protect.py](../tests/unit/test_protect.py) (EFS; bản gọi EFS thật bật bằng `CR_TEST_EFS=1`).

---

## 9. Triển khai nhiều máy và bảo vệ dữ liệu

**Ai giữ gì:** máy người dùng giữ tệp hợp đồng và CSDL `app.db` (lịch sử, Playbook, cache) — không
bao giờ gửi đi, và có thể mã hóa bằng EFS (bảng dưới). Máy chủ GPU chỉ nhận từng điều khoản qua HTTPS, trả JSON, không lưu gì. Về kỹ thuật
đó chỉ là một lời gọi HTTP tới IP của máy chủ, như trình duyệt mở một trang web.

| Cách bố trí | Địa chỉ ứng dụng gọi | Cần làm thêm |
|---|---|---|
| Một máy (đang dùng khi phát triển) | `https://127.0.0.1:8443` | Không; dữ liệu không rời khỏi máy |
| Nhiều máy trong LAN | `https://<IP LAN>:8443` | `make_certs.sh <IP LAN>` (CA giữ nguyên), `CR_PUBLISH=<IP LAN>` rồi `docker compose up -d --force-recreate edge gateway`, mở tường lửa 8443 cho mạng Private, mỗi máy một token + tệp `ca.crt` (bật mTLS thì thêm chứng chỉ máy khách) |
| Máy chủ ở địa điểm khác | `https://<IP VPN>:8443` | Nối các văn phòng bằng VPN (site-to-site hoặc WireGuard/Tailscale); máy chủ chỉ nghe trên IP VPN, **không** mở cổng ra Internet. Không phải sửa mã |

Không nên: mở thẳng cổng 8443 ra Internet (máy chủ lộ diện, chỉ còn token bảo vệ); thuê GPU cloud
hay gọi API mô hình thương mại (hợp đồng rời khỏi doanh nghiệp — mã nguồn cố ý không có kết nối nào
như vậy).

**Các lớp bảo vệ dữ liệu** (đã có trong mã):

| Lớp | Chống | Ở đâu |
|---|---|---|
| Mã hóa TLS | Nghe lén trên đường truyền | `host_client.py` từ chối HTTP với mọi địa chỉ ngoài localhost; gateway chạy bằng `server.crt` |
| Xác thực máy chủ bằng CA nội bộ | Giả làm máy chủ để hứng hợp đồng (man-in-the-middle) | Client chỉ tin `ca.crt`, không bao giờ tắt kiểm tra chứng chỉ |
| Token có hạn | Máy lạ dùng AI; token lộ dùng mãi | Host lưu SHA-256, so bằng `hmac.compare_digest`; mặc định hạn 180 ngày, `rotate` cho token mới và giữ token cũ thêm 7 ngày, `revoke` có hiệu lực ngay. Hết hạn → 401 kèm ngày hết hạn; app hiện hạn còn lại, cảnh báo khi ≤ 14 ngày (header `X-Token-Expires`, không đổi schema) |
| mTLS (tùy chọn) | Token bị lộ | `CR_TLS_CLIENT_CA`: máy khách phải có thêm chứng chỉ do CA nội bộ ký (`make_certs.sh client <mã máy>`) |
| Gateway không có đường ra | Mã gateway (hoặc thư viện) bị xâm nhập gửi điều khoản ra ngoài | Gateway chỉ ở hai mạng `internal`; relay `edge` (`relay.py`) là nơi duy nhất công bố cổng, chuyển nguyên byte TLS nên chỉ thấy bản mã |
| Gửi tối thiểu | Lộ cả hợp đồng nếu host bị xâm nhập | Mỗi yêu cầu một điều khoản; log chỉ có request_id, máy, số token, độ trễ |
| Mã hóa dữ liệu trên máy người dùng | Mất máy, tháo ổ đĩa, tài khoản Windows khác đọc | `storage/protect.py`: EFS cho cả thư mục dữ liệu (app.db, checkpoints.db, bản sao hợp đồng); bật trong Cài đặt, áp dụng ở lần mở sau |

Vì sao EFS chứ không SQLCipher: bản sao hợp đồng (`documents/`) và `checkpoints.db` cũng nhạy cảm
như `app.db`; SQLCipher chỉ mã hóa được một tệp SQLite, lại phải thay trình điều khiển SQLite (khó
đi cùng sqlite-vec và aiosqlite). EFS mã hóa cả thư mục, tệp tạo sau tự kế thừa, khóa gắn với tài
khoản Windows nên ứng dụng không phải giữ mật khẩu nào.

**Đã thử trên máy thật (23/12/2026):** relay + gateway trong mạng internal: yêu cầu qua relay trả
200, từ trong gateway không kết nối được 1.1.1.1 hay phân giải được `registry.ollama.ai`; mTLS: thiếu
chứng chỉ hoặc chứng chỉ do CA khác ký đều bị từ chối, chạy qua relay vẫn được; EFS: `cipher /c`
báo tệp mới tạo đã mã hóa, chỉ tài khoản đang dùng giải mã được.

**Kiểm cách ly trên máy chủ đang chạy:** `uv run python host/scripts/check_isolation.py` đọc
`docker inspect` và báo từng lớp (mô hình không có đường ra, chỉ edge công bố cổng, gateway không có
đường ra, máy chủ có Internet không) kèm token chưa có hạn.

**Còn lại:** lớp 4 (máy chủ không nối Internet khi xử lý hợp đồng thật) là việc vận hành, script
chỉ báo; relay `edge` vẫn có đường ra (cần để Docker công bố cổng) nhưng không có khóa, token hay
bản rõ; chưa có danh sách thu hồi chứng chỉ máy khách (thu hồi token là đủ cắt truy cập); máy
Windows Home không có EFS, phải dùng BitLocker / Device Encryption.

---

## Phụ lục — tệp theo module (tra nhanh)

| Module | Thư mục / tệp chính |
|---|---|
| 1 Nền tảng | `pyproject.toml`, `shared/src/cr_shared/schemas/`, `client/src/cr_client/concurrency.py`, `.github/workflows/ci.yml` |
| 2 Giao diện | `client/src/cr_client/ui/`, `app.py`, `context.py` |
| 3 Xử lý tài liệu | `client/src/cr_client/document_engine/`, `tools/make_fixtures.py` |
| 4 AI Agent | `client/src/cr_client/ai_agent/`, `client/src/cr_client/rules/`, `knowledge.py` |
| 5 Lưu trữ | `client/src/cr_client/storage/`, `client/src/cr_client/services/` |
| 6 Nghiệp vụ & dữ liệu | `client/src/cr_client/assets/`, `tools/build_law_articles.py`, `tools/build_law_full.py`, `tools/make_dataset.py`, `tools/make_dataset_v2.py`, `tools/clause_bank_v2.py`, `tools/eval.py`, `data/`, `reports/` |
| 7 Kiểm thử & đóng gói | `tests/`, `packaging/` |
| 8 Máy chủ suy luận | `host/src/cr_host/` (gồm `relay.py`), `host/docker/`, `host/scripts/` (gồm `check_isolation.py`), `host/finetune/` |
