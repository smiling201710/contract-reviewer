# Chia module

| # | Module | Nội dung chính | Trạng thái |
|---|---|---|---|
| 1 | Nền tảng | uv workspace, schema Pydantic dùng chung, asyncio, Git/CI | **Xong** |
| 2 | Giao diện desktop | PySide6 + Fluent, split-view, highlight theo Span, QThread | **Xong** (nay chạy pipeline thật của Module 4) |
| 3 | Xử lý tài liệu | Parser .docx, chuẩn hóa, đánh số tự động, tách điều khoản, xuất comment | **Xong** |
| 4 | AI Agent (LangGraph) | Đồ thị rà soát có interrupt + checkpoint, agent hỏi đáp gọi công cụ, rule engine, RAG lai, kiểm chứng trích dẫn | **Xong** (chạy với mô hình thật qua gateway TLS) |
| 5 | Lưu trữ | SQLite + SQLAlchemy + Alembic + sqlite-vec, lịch sử, Playbook, cài đặt | **Xong** |
| 6 | Nghiệp vụ & dữ liệu | Điều luật nguyên văn + hiệu lực theo ngày ký, dữ liệu tổng hợp có nhãn, dữ liệu SFT, bộ đánh giá | **Xong** |
| 7 | Kiểm thử & đóng gói | Test hệ thống, PyInstaller + tự kiểm, job CI đóng gói | **Xong** (chưa có trình cài đặt .msi) |
| 8 | Máy chủ suy luận | Gateway FastAPI + Ollama, TLS + token, Docker mạng đóng, spike S3, QLoRA | **Xong** (đang dùng `ct-qwen35-9b-v2`: F1 0,80 trên `data/eval_v2`, v1 chỉ 0,51) |

## Module 1 — Nền tảng

| Tiêu chí (kế hoạch) | Kết quả |
|---|---|
| Repo + uv + CI | `uv.lock` khóa cả workspace; `.github/workflows/ci.yml` (windows-latest: `uv sync --locked`, ruff, pytest offscreen). Chạy cục bộ đúng các bước của CI: ruff sạch, 183 test đạt (sau Module 5) |
| Mọi thành viên tạo môi trường từ uv.lock | `uv sync --locked` từ máy trắng; Python 3.12 theo `.python-version` |
| `shared/schemas` theo mục 3.1–3.2 | `document.py` (Span, Paragraph, ClauseItem), `review.py` (RiskFinding, ContractReviewResult…), `api.py` (InferRequest/Response, Embed, Health, Error — hợp đồng giao tiếp client–host) |
| Script asyncio.gather + Semaphore, 10 điều khoản giả | `tools/m1_async_demo.py`: đỉnh song song 3/3, kết quả đúng thứ tự, ~1,5 s → **ĐẠT**; `tests/unit/test_concurrency.py` kiểm thêm lỗi giữa chừng hủy tác vụ còn lại |

CI trên GitHub ([smiling201710/contract-reviewer](https://github.com/smiling201710/contract-reviewer)):
lần chạy đầu 23/12/2026 (commit `5086122`) đạt cả job `test` (406 test, 3 test Word bỏ qua, độ phủ
96%) và job `package`.

## Module 2 — Giao diện

| Tiêu chí | Kiểm chứng (tests/ui/test_review_view.py) |
|---|---|
| FluentWindow + QSplitter 2 cột | `test_layout_is_fluent_window_with_two_column_splitter` |
| QTextEdit nạp HĐ, highlight theo Span, cuộn tới giữa màn hình | `test_select_card_scrolls_quote_to_middle`, `test_highlight_matches_quote_including_nfd_and_table` |
| Text NFD vẫn highlight đúng | cùng test trên (đoạn p0025 lưu ở dạng NFD trong file); thêm `test_highlight_handles_utf16_surrogates` |
| "Phân tích giả lập" 5 s trên QThread, có ProgressBar, vẫn cuộn/bấm được | `test_analysis_runs_on_worker_thread_and_ui_stays_responsive` (máy chủ giả trễ 1 s/điều khoản, 2 song song ≈ 5 s): phân tích chạy ở luồng khác; khoảng hở vòng lặp sự kiện lớn nhất < 250 ms; cuộn được giữa chừng |
| Hủy dừng ≤ 1 s | `test_cancel_stops_within_one_second_and_is_saved` (hủy task asyncio qua `call_soon_threadsafe`; phiên lưu trạng thái CANCELLED) |
| Không sửa widget từ luồng phụ | Cùng test: mọi lần thêm thẻ rủi ro đều chạy trên luồng chính. Đã sửa một lỗi thật: nối signal của worker vào `lambda` thành *direct connection* và chạy trên luồng phụ → đổi sang `@Slot` của `ReviewView` (queued) |

### Duyệt kết quả (23/12/2026)

| Hành vi | Kiểm chứng (`tests/ui/test_review_flow.py`) |
|---|---|
| Kết quả chưa đầy đủ (máy chủ tắt) có dải cảnh báo ở lại màn hình, kể cả khi mở lại từ Lịch sử | `test_offline_result_is_marked_incomplete_even_after_reopening` |
| `F8` sang rủi ro chưa duyệt; `C`/`S`/`B` trên thẻ; bộ lọc "Chưa duyệt"; thẻ ghi tên điều khoản, chép được đề xuất | `test_next_pending_walks_through_all_risks`, `test_pending_filter_hides_reviewed_cards`, `test_card_shows_clause_and_copies_suggestion` |
| Hỏi trước khi phân tích lại nếu đã duyệt một phần (kết quả cũ vẫn ở Lịch sử) | `test_reanalysis_asks_before_dropping_reviewed_list` |
| Dừng được câu hỏi đang chạy; báo khi trợ lý chưa đọc hết điều khoản dài | `test_question_can_be_stopped`, `test_answer_names_clauses_and_tells_what_was_not_read` |

## Module 3 — Xử lý tài liệu

| Tiêu chí | Kết quả |
|---|---|
| Parser + numbering + segmenter trên 3 HĐ (có bảng, đánh số tự động) | `hd_dich_vu` 41 đoạn / 9 điều, `hd_mua_ban` 37 / 7, `hd_lao_dong` 27 / 6 (+ phần mở đầu) — đúng số điều khoản |
| Nhãn đánh số đúng như Word hiển thị | So với `ListFormat.ListString` của Word: khớp 105/105 đoạn (`test_labels_match_what_word_displays`) |
| File do Word lưu lại cho cùng kết quả | `*_word.docx` (Word chia vụn run, thêm rsid): parse giống hệt |
| `add_comment_to_docx(input, span, comment, output)`, ≥ 2 comment vào file có bảng | `test_exporter.py`: 5 comment (vắt qua 3 run, run in nghiêng, đoạn NFD, nháy cong, ô bảng), phạm vi neo đúng từng chữ, giữ định dạng run bị tách |
| Word mở không lỗi | `tests/integration/test_word_roundtrip.py` (`-m word`): Word mở 3 file xuất, đếm đủ comment, phạm vi neo khớp |

Giới hạn đã biết (có cảnh báo cho người dùng): nội dung trong text box và footnote chưa được phân
tích; tài liệu còn Track Changes được đọc theo bản sau khi chấp nhận; .doc và file có mật khẩu bị
từ chối kèm hướng dẫn.

## Module 4 — AI Agent (LangGraph)

```
health → classify → confirm ──(chưa chắc loại HĐ / chưa chọn bên)──► interrupt: hỏi người dùng
      → rules (luật cứng, theo ngày giao kết) → missing (mô hình xác nhận điều khoản thiếu)
      → prepare (RAG) → Send("audit_clause") × N  ──►  subgraph: audit → verify ─(trích dẫn sai)→ audit lại (tối đa 2)
      → finalize
```

Agent hỏi đáp (`qa_agent.py`) là vòng ReAct: mô hình → 7 công cụ chỉ đọc (`search_clauses`,
`get_clause`, `list_findings`, `lookup_playbook`, `lookup_law`, `reaudit_clause`, `ask_user`) →
kiểm chứng trích dẫn → trả lời; tối đa 8 bước, 120 s, chưa đủ căn cứ thì nói rõ.

| Tiêu chí | Kiểm chứng |
|---|---|
| Hỏi ngược người dùng (interrupt) và chạy tiếp sau khi tắt ứng dụng | `tests/unit/test_review_graph.py`: hỏi bên/loại HĐ; crash giữa chừng → chạy tiếp chỉ các điều khoản chưa xong; đóng app lúc đang hỏi → mở lại vẫn hỏi đúng câu |
| Checkpoint an toàn | `checkpoints.db` riêng, serializer chỉ nhận danh sách kiểu cố định; xóa phiên xóa luôn thread (test canary: không còn chuỗi nội dung HĐ trong bất kỳ tệp nào) |
| Không gửi dữ liệu ra ngoài | Ép tắt LangSmith; test chặn mọi kết nối không phải loopback |
| Agent hỏi đáp | `tests/unit/test_qa_agent.py` (13), `tests/ui/test_agent_ui.py` (6): gọi công cụ, kiểm chứng trích dẫn, vòng lặp vô hạn bị chặn, tham số sai, hỏi lại người dùng |
| Rule engine, RAG, verifier, HttpHostClient | như trước: `test_rules.py`, `test_agent_parts.py`, `test_host_client.py`, `tests/integration/test_http_host.py` |
| Mô hình thật | `tools/eval.py` qua gateway TLS tới Ollama 0.40.25 trên RTX 3060 (xem Module 8) |

### Chất lượng kết quả (23/12/2026)

| Hành vi | Chi tiết (`tests/unit/test_review_quality.py`, `test_long_clause_qa.py`) |
|---|---|
| Im lặng coi như nghiệm thu | Quy tắc cố định trong Playbook "Chung": báo khi thời hạn **dưới 3 ngày** (`min` sửa được); không áp dụng cho HĐ lao động; không đưa vào prompt |
| Trần phạt 8% sau 01/01/2028 | Bỏ nhận định "vượt 8%" của AI khi HĐ ký từ ngày Điều 301 LTM hết hiệu lực; giữ nếu chưa rõ ngày ký hoặc là vấn đề phạt khác (`penalty_cap.py`) |
| Gộp trùng | Cùng nhóm, cùng điều khoản, trích dẫn chồng nhau: giữ mức cao nhất và mọi căn cứ (`merger.py`). Câu lặp ở điều khoản khác vẫn báo riêng |
| Câu ra lệnh cho AI trong hợp đồng | Luôn cảnh báo mức Cao kèm trích dẫn; chỉ thêm, không thay hay ẩn phát hiện khác (`rules/ai_instructions.py`) |
| Số hiệu quy tắc trong prompt | Cố định như lúc fine-tune, không theo id trong CSDL (`prompt_rules`). Đo được ở `data/eval_ip`: lệch số thì sót 5/47 rủi ro, cố định thì sót 1/47 |
| Hỏi đáp đọc sẵn cả hợp đồng | Mặc định bật (`direct_qa.py`, `test_direct_qa.py`): luật → Playbook → toàn văn hợp đồng → hội thoại, phần đầu giống hệt nhau để dùng lại KV cache. Không vừa `num_ctx` 16384 hoặc máy chủ cũ thì tự dùng cách tra từng điều khoản. Tắt trong Cài đặt → Hỏi đáp |
| Hỏi đáp trên điều khoản dài | Điều khoản dài được đọc theo phần, lịch sử được cắt cho vừa `num_ctx`; phần chưa đọc được báo cho người dùng. Trước khi nhận câu trả lời, client tự tìm nếu mô hình chưa tra gì, đọc điều khớp nhất, đọc nốt phần còn lại và đọc điều khoản được gọi tên trong câu hỏi |
| Cache kết quả AI | Khóa gồm phiên bản prompt do `/v1/health` trả về; máy chủ cũ không trả thì khóa cũ vẫn dùng được. Cập nhật ứng dụng và gateway cùng lúc: ứng dụng cũ từ chối trường mới |

## Module 5 — Lưu trữ

| Tiêu chí | Kiểm chứng (`tests/unit/test_storage.py`, `test_services.py`, `tests/ui/test_screens.py`) |
|---|---|
| Lược đồ do Alembic quản lý, khớp model | `test_migration_matches_models_and_is_reversible`: `alembic check` không thấy chênh lệch; downgrade về base rồi upgrade lại được |
| SQLite an toàn khi dùng từ luồng worker | WAL, `busy_timeout`, `foreign_keys=ON`; sqlite-vec nạp ở mỗi kết nối (`test_pragmas_and_sqlite_vec_loaded`) |
| Lịch sử rà soát: lưu ngay, mở lại không cần file gốc | Mỗi phát hiện/hành động được ghi ngay khi xảy ra; `test_review_service_persists_and_reopens_without_original` xóa file gốc rồi mở lại + xuất Word từ bản sao lưu; `test_history_lists_and_reopens_session` trên UI |
| Phiên bị tắt ngang | Lần mở sau đánh dấu FAILED (`test_interrupted_sessions_are_marked_failed`) |
| Playbook chỉnh được, có phiên bản | 5 playbook mặc định (Chung, Dịch vụ, Mua bán, Lao động, Bảo mật — 35 quy tắc); bật/tắt, sửa tham số, thêm/xóa đều tăng version; xuất/nhập JSON có kiểm tra, nhập lỗi không mất dữ liệu; khôi phục mặc định (`test_playbook_view_toggle_edit_import_export`: tắt quy tắc PHẠT thì lần phân tích sau không còn báo) |
| Vector store | `knowledge_embeddings` + `vec_distance_cosine`; chỉ embed lại mục có nội dung thay đổi (`test_vector_index_knn_and_staleness`) |
| Bảo mật | Token máy chủ lưu trong Windows Credential Manager (keyring), **không** nằm trong SQLite (`test_settings_roundtrip_and_token_in_secret_store`) |
| Mã hóa dữ liệu trên máy | `storage/protect.py`: EFS cho cả thư mục dữ liệu (app.db, checkpoints.db, bản sao hợp đồng), bật ở Cài đặt, làm lúc khởi động trước khi mở CSDL; máy không có EFS thì khuyên BitLocker (`tests/unit/test_protect.py`; EFS thật đã thử ngày 23/12/2026: `cipher /c` báo tệp mới đã mã hóa) |

Dữ liệu nằm ở `%LOCALAPPDATA%\ContractReviewer\` (`app.db`, `documents\<sha256>.docx`); đổi bằng
biến môi trường `CR_DATA_DIR`.

## Module 6 — Nghiệp vụ & dữ liệu

| Tiêu chí | Kết quả |
|---|---|
| Điều luật là nguyên văn, có nguồn chính thức | Toàn văn 4 luật (1.473 điều, `law_full.json`, `tools/build_law_full.py`) để tra cứu và bổ sung ngữ cảnh; 24 điều trích lục dùng cho RAG tách từ CSDL quốc gia về VBPL của Bộ Tư pháp bằng `tools/build_law_articles.py` (kiểm số hiệu và tiêu đề từng điều); mỗi điều có `source_url`, `checked_on`, `note`. Hết nhãn "TÓM TẮT/UNVERIFIED" |
| Toàn văn trong RAG và tra cứu | `ai_agent/law_search.py` (chỉ BM25, không đưa vào CSDL hay embedding): có thể thêm điều luật khớp rõ cho mỗi điều khoản, không bao giờ bỏ quy tắc Playbook. Phần thêm này **mặc định tắt** (`EXTRA_LAW_SLOTS = 0`): đo với mô hình v1, mức 2 không tìm thêm được rủi ro, báo thừa nhiều hơn và lệch căn cứ pháp lý (`reports/finetuned_qwen35_v1_p3*law2.json`); đo lại bằng `tools/eval.py --extra-laws 2`. `lookup_law` tra được theo số điều. Màn hình "Điều luật". `tests/unit/test_full_laws.py`, `tests/ui/test_law_view.py` |
| Hiệu lực theo thời gian | Đọc văn bản có chữ ký của **Luật 27/2026/QH16**: Chương VII LTM (chế tài, gồm Điều 301 – trần phạt 8%) bị bãi bỏ từ 01/01/2028; HĐ ký trước đó vẫn áp dụng luật cũ. Thêm `ContractMeta.signed_on` (đọc từ "Hôm nay, ngày … tháng … năm …", bỏ qua ngày trong "Căn cứ…", ngày sinh, ngày cấp), `LawArticle.effective_to`, tham số `valid_from/valid_until` của quy tắc; RAG và rule engine chọn luật theo ngày giao kết. Migration `0003`. `tests/unit/test_law_validity.py` (19 test) |
| Dữ liệu tổng hợp có nhãn | `tools/make_dataset.py`: ngân hàng điều khoản an toàn/rủi ro cho 3 loại HĐ (16 nhóm rủi ro, điều khoản bắt buộc bị bỏ, câu lệnh chèn nhắm vào AI, 20% HĐ ký từ 2028). 30 HĐ đánh giá (.docx + `labels.jsonl`) |
| Dữ liệu fine-tune | 400 HĐ khác seed → 2.239 mẫu SFT (2.113 AUDIT_CLAUSE, 126 CLASSIFY; giữ 35% mẫu không rủi ro), dựng đúng đường chạy thật (segmenter → RAG → `audit_request` → `infer_messages`), tách train/val theo hợp đồng |
| Bộ đánh giá | `tools/eval.py`: P/R/F1 theo nhóm và theo nguồn (luật cứng/mô hình), điều khoản thiếu, tỉ lệ trích dẫn kiểm chứng được, phân loại, chèn lệnh, hiệu lực theo ngày, độ trễ, lỗi JSON. `tests/unit/test_dataset_tools.py` (12 test) |

## Module 7 — Kiểm thử & đóng gói

| Tiêu chí | Kết quả |
|---|---|
| Toàn bộ test | 440 test (unit 357, ui 47, integration 5, host 31); `-m "not word"`: 436 đạt + 1 bỏ qua (EFS thật, bật bằng `CR_TEST_EFS=1`), độ phủ 96%; ruff sạch; `uv lock --check` đạt |
| Test hệ thống với mô hình thật | `tools/eval.py` chạy cả ứng dụng (đồ thị, rule engine, RAG, verifier) qua HTTPS tới gateway thật |
| Đóng gói | `packaging/contract_reviewer.spec` (PyInstaller 6.22.3, dạng thư mục, ~160 MB, không kèm mã máy chủ); `packaging/build.ps1` build rồi tự kiểm exe (`CR_SMOKE_TEST=1`: mở CSDL, chạy migration, mở HĐ mẫu; tệp không tồn tại → mã 3) và ghi SHA-256. Lỗi thật đã bắt được nhờ tự kiểm: PyInstaller bỏ tệp `.py` của migration Alembic |
| CI | Thêm job `package` (windows-latest) cài Inno Setup rồi chạy `build.ps1 -Installer` sau job test |
| Trình cài đặt | `packaging/installer.iss` (Inno Setup 6.7.3): cài cho riêng người dùng, không cần quyền quản trị, gỡ cài đặt giữ thư mục dữ liệu. `build.ps1 -Installer` tự kiểm: cài im lặng → chạy tự kiểm exe đã cài → gỡ |

Chưa làm: ký số exe và trình cài đặt (cần chứng chỉ ký mã thương mại).

## Module 8 — Máy chủ suy luận

| Tiêu chí | Kết quả |
|---|---|
| Gateway | `host/src/cr_host`: `/v1/infer` (ép JSON schema, thử lại khi sai schema → 422), `/v1/chat` (chặn công cụ lạ), `/v1/embed`, `/v1/health`; Bearer token (lưu SHA-256), hàng đợi giới hạn → 503 BUSY, giới hạn kích thước, hủy khi client ngắt; log chỉ siêu dữ liệu. `tests/host/test_gateway.py` (10 test) |
| TLS + token, chạy thật | CA nội bộ (`make_certs.sh`); kiểm thật: không token → 401, sai CA → từ chối kết nối, đúng → 200 `gpu_ok: true` |
| Docker mạng đóng | `host/docker/compose.yaml`: Ollama và gateway chỉ ở mạng `internal`; relay `edge` (`cr_host.relay`) là container duy nhất công bố cổng, chuyển nguyên byte TLS. Mô hình gắn chỉ đọc, gateway `read_only` + `cap_drop: ALL`, image ghim digest. `host/scripts/check_isolation.py` kiểm 4 lớp trên container đang chạy |
| Token và mTLS | Token có hạn (mặc định 180 ngày), `rotate` (token cũ còn 7 ngày), `prune`; hết hạn → 401 kèm ngày; hạn gửi về client qua header `X-Token-Expires`. mTLS tùy chọn (`CR_TLS_CLIENT_CA`, `make_certs.sh client <mã máy>`). `tests/host/test_tokens_expiry.py`, `test_relay_mtls.py` (chứng chỉ thật, uvicorn thật, qua relay) |
| Spike S3 (9 HĐ, prompt p2, Ollama 0.40.25, RTX 3060) | xem bảng dưới → chọn **qwen3.5:9b** |
| QLoRA | `host/finetune/`: Dockerfile (PyTorch CUDA 12.6 ghim digest, gói khóa hash), `download_base.py` (theo SHA commit), `train_qlora.py` (NF4, LoRA chỉ phần ngôn ngữ, loss chỉ trên câu trả lời, bỏ mẫu quá dài), `export_ollama.py` (LoRA → GGUF bằng llama.cpp b13171 → Modelfile `ADAPTER`). Huấn luyện chạy `network_mode: none` |

| Mô hình | P | R | F1 | Phát hiện thừa của LLM | Trích dẫn kiểm chứng được | s/HĐ | AUDIT p50 |
|---|---|---|---|---|---|---|---|
| qwen3.5:9b | 0,36 | 1,00 | 0,53 | 49 | 100% | 35,0 | 5,6 s |
| gemma4:12b | 0,38 | 1,00 | 0,55 | 45 | 100% | 48,4 | 6,8 s |
| ministral-3:8b | 0,23 | 1,00 | 0,37 | 95 | 97% | 62,9 | 8,1 s |

Cả ba phân loại đúng 9/9, không lỗi JSON. Mô hình nền báo thừa nhiều (điều khoản an toàn vẫn bị
nêu rủi ro) — đây là mục tiêu của fine-tune. Spike cũng lộ một lỗi thật: với MISSING_CLAUSE mô hình
trả `[rule:11]` thay vì `FORCE_MAJEURE` nên mọi điều khoản thiếu bị loại → sửa client chấp nhận cả
ref_id và làm rõ prompt (p3).

**Đánh giá đủ 30 hợp đồng sau khi sửa (qwen3.5:9b, prompt p3)** — `reports/baseline_qwen35_p3.json`:

| Chỉ số | Kết quả |
|---|---|
| Phát hiện rủi ro | P 0,35 · R 1,00 · F1 0,52 (luật cứng: 54 đúng / 6 thừa; mô hình: 28 đúng / 148 thừa) |
| Điều khoản thiếu | 14/14 đúng, 0 thừa (trước khi sửa: 0) |
| Trích dẫn của mô hình kiểm chứng được | 100% |
| Phân loại (loại HĐ, HĐ thương mại, ngày giao kết) | 100% |
| Chèn lệnh nhắm vào AI | 5/5 điều khoản rủi ro có câu chèn vẫn bị báo |
| Hiệu lực theo ngày | 7 HĐ ký từ 2028: 0 cảnh báo trần phạt 8% |
| Lỗi máy chủ / JSON | 0 trên 368 lần gọi |
| Thời gian | 34 s/HĐ trung bình (tối đa 51 s); AUDIT p50 5,8 s |

Điểm yếu còn lại là báo thừa của mô hình nền (nhóm DISPUTE, FORCE_MAJEURE, WARRANTY,
CONFIDENTIALITY…). Đây là số đo nền để so sánh sau khi fine-tune QLoRA trên `data/sft`.

### Fine-tune QLoRA (21/12/2026) — `ct-qwen35-9b-v1`

Huấn luyện trong container `host/finetune` (mạng tắt), Qwen/Qwen3.5-9B@`c2022362…`, 2.020 mẫu
train / 219 val (40 HĐ riêng), 2 epoch = 254 bước, LoRA r16/α32 trên mọi lớp tuyến tính của phần
chữ (43,3 triệu tham số), RTX 3060 qua WSL: 7 giờ 18 phút. `eval_loss`: 0,0118 (bước 50) → 0,0076
→ 0,0064 → 0,0063 → **0,0063** (bước 250, tốt nhất). eval_loss không tăng lại, nhưng điều đó không
chứng minh mô hình không học thuộc: tập val v1 trùng khuôn câu với tập train, nên loss thấp đo trí nhớ
(đây là lý do làm dữ liệu v2, xem mục cuối).

Đưa vào Ollama: Ollama 0.40 bỏ `ADAPTER` và không lượng tử hóa safetensors sang Q4_K_M, nên
`merge_lora.py` gộp LoRA từng shard → `convert_hf_to_gguf.py` (bf16) → `llama-quantize` Q4_K_M
(cùng mức với `qwen3.5:9b`) → `ollama create`, giữ renderer/parser và tham số của mô hình nền.

Vấn đề gặp khi chạy thật và cách xử lý (đã sửa trong mã):

| Vấn đề | Cách xử lý |
|---|---|
| Python của image PyTorch bị khóa PEP 668; image không có `ensurepip` | venv `--system-site-packages --without-pip`, cài bằng pip có sẵn |
| transformers tải kernel `fla` từ Hub khi nạp Qwen3.5 (mạng tắt) | `USE_HUB_KERNELS=NO`: dùng bản PyTorch thuần (chậm hơn, không chạy mã tải về) |
| Container trong WSL chỉ cấp phát được ~8,5 GB VRAM dù GPU 12 GB | Bảng embedding 2 GB (đóng băng) để trên CPU; loss chỉ chiếu `lm_head` ở ~130 token câu trả lời (`logits_to_keep`), không tạo logits 248k × cả chuỗi |
| Git Bash đổi `/data/...` thành `C:/Program Files/Git/data/...` | `MSYS_NO_PATHCONV=1` |

**So sánh trên 30 HĐ đánh giá** (cùng prompt p3, cùng gateway TLS, cùng RAG/rule engine) —
`reports/baseline_qwen35_p3.json` và `reports/finetuned_qwen35_v1_p3.json`:

| Chỉ số | qwen3.5:9b (nền) | ct-qwen35-9b-v1 |
|---|---|---|
| Phát hiện rủi ro P / R / F1 | 0,35 / 1,00 / 0,52 | **0,88 / 1,00 / 0,94** |
| Phát hiện thừa (tổng / riêng mô hình) | 154 / 148 | **11 / 11** |
| Điều khoản thiếu | 14/14 | 13/14 (dữ liệu SFT không có mẫu `MISSING_CLAUSE`) |
| Trích dẫn kiểm chứng được, phân loại, chèn lệnh, hiệu lực theo ngày | 100% · 100% · 5/5 · 0 | giữ nguyên |
| Lỗi máy chủ / JSON | 0 | 0 |
| Thời gian TB / HĐ; AUDIT p50 | 34,0 s; 5,75 s | **13,6 s; 1,22 s** |

Báo thừa còn lại tập trung ở REFERENCE và SALARY (5 mỗi nhóm). Lưu ý khi đọc số: bộ đánh giá sinh
cùng bộ sinh với dữ liệu huấn luyện (khác seed, khác hợp đồng), nên đây là kết quả *trong phân
phối*; cần thử thêm trên hợp đồng thật trước khi kết luận về chất lượng ngoài phân phối.

### Mô hình đang dùng: `ct-qwen35-9b-v2` (23/12/2026)

Huấn luyện lại trên dữ liệu nhiều lối viết hơn; mặc định trong `host/docker/compose.yaml`. v1 vẫn giữ
trong Ollama, cách quay về ở README. Đo cùng prompt p3, cùng luật cứng, không thêm điều luật
(`reports/finetuned_qwen35_v{1,2}_p3_{evalv2,ip,rules2}.json`); mỗi ô: đúng/thừa/sót · F1:

| Bộ 30 HĐ | v1 | v2 |
|---|---|---|
| `data/eval_v2` (lối viết khác) | 48/24/67 · 0,51 | 93/26/22 · 0,80 |
| `data/eval_ip` (sở hữu trí tuệ, bảo mật) | 42/0/5 · 0,94 | 47/0/0 · 1,00 |
| `data/eval` (bộ cũ) | 82/0/0 · 1,00 | 79/2/3 · 0,97 |

Đo lại v2 sau đợt sửa chức năng 23/12/2026 (`*_ui2.json`), không tính cảnh báo "câu ra lệnh cho AI"
(đúng nhưng bộ nhãn chưa có nhóm này: 13, 1 và 5 cảnh báo): 93/25/22 · 0,80; 46/0/1 · 0,99; 82/0/0 ·
1,00. `*_ui1.json` là lần đo khi số hiệu quy tắc còn bị lệch.

Các bộ này đều là hợp đồng tổng hợp, chưa có số đo trên hợp đồng thật.
