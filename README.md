# Contract Reviewer

Ứng dụng desktop rà soát hợp đồng tiếng Việt và phát hiện rủi ro pháp lý bằng AI Agent.
Kiến trúc client–host (kế hoạch bản 3): máy người dùng chỉ đọc tài liệu, đóng gói yêu cầu theo
RAG và gửi tới máy chủ suy luận nội bộ (Docker, mạng đóng); hợp đồng không rời mạng nội bộ.

Trạng thái: **Module 1–5 xong** (mô hình hiện là máy chủ giả; máy chủ thật ở Module 8). Xem [docs/modules.md](docs/modules.md).

## Chạy thử

Cần [uv](https://docs.astral.sh/uv/) (uv tự tải Python 3.12 nếu máy chưa có).

```powershell
uv sync --locked                       # tạo .venv đúng theo uv.lock (có kiểm tra mã băm)
uv run contract-reviewer               # mở ứng dụng
uv run contract-reviewer tests\fixtures\contracts\hd_dich_vu.docx
```

Trong ứng dụng: **Mở hợp đồng** → (tùy chọn chọn loại HĐ / bên mình) → **Phân tích** (có thể
**Hủy**) → bấm thẻ rủi ro để nhảy tới đoạn văn → **Chấp nhận / Sửa / Bỏ qua** → **Xuất Word** (file
mới có comment, gồm cả các điều khoản còn thiếu; file gốc không bị sửa). Phím tắt: `F8` sang rủi ro
chưa duyệt kế tiếp; trên thẻ: `C` chấp nhận, `S` sửa, `B` bỏ qua. Các trang khác: **Lịch sử** (mở lại phiên cũ), **Playbook**
(bật/tắt, sửa ngưỡng, nhập/xuất JSON), **Cài đặt** (máy chủ suy luận, token, số luồng).

Mặc định ứng dụng dùng máy chủ giả chạy ngay bên trong. Để thử qua HTTP như máy chủ thật:

```powershell
uv run python tools/fake_host_server.py --port 8765 --token dev-token
# Cài đặt → Máy chủ suy luận nội bộ, địa chỉ http://127.0.0.1:8765, token dev-token → Kiểm tra kết nối
```

Dữ liệu (SQLite + bản sao hợp đồng) nằm ở `%LOCALAPPDATA%\ContractReviewer`; đặt `CR_DATA_DIR`
để dùng thư mục khác. Cài đặt → **Bảo vệ dữ liệu trên máy này** → *Mã hóa thư mục dữ liệu* mã hóa
cả thư mục bằng EFS của Windows (áp dụng ở lần mở sau; chỉ tài khoản Windows đó đọc được). Máy
Windows Home không có EFS: bật BitLocker / Device Encryption cho ổ đĩa.

## Máy chủ suy luận (Module 8)

Máy chủ chạy trên chính máy có RTX 3060 12 GB. Hai cách chạy:

**A. Docker (mục tiêu triển khai, mạng `backend` đóng):** cần WSL 2 + Docker Desktop.

```powershell
# PowerShell "Run as Administrator", trong host\scripts
.\install_host_windows.ps1 -Step wsl      # cài WSL 2, rồi khởi động lại máy
.\install_host_windows.ps1 -Step docker   # Docker Desktop (kiểm chữ ký Docker Inc trước khi cài)
.\install_host_windows.ps1 -Step check    # WSL, Docker, GPU trong container
```

```bash
bash host/scripts/make_certs.sh                 # CA nội bộ + chứng chỉ máy chủ (host/docker/secrets/)
uv run python -m cr_host.tokens --file host/docker/secrets/tokens.txt add desktop-01   # in token 1 lần, hạn 180 ngày
docker compose -f host/docker/compose.yaml up -d --build   # mặc định: ct-qwen35-9b-v2 (fine-tune)
uv run python host/scripts/check_isolation.py   # kiểm 4 lớp cách ly trên container đang chạy
```

Ba container: `ollama` và `gateway` chỉ nằm trong mạng internal (không có đường ra Internet);
`edge` là relay TCP duy nhất công bố cổng 8443, chuyển nguyên byte TLS nên chỉ thấy bản mã.

Token và chứng chỉ (chạy trong thư mục `contract-reviewer`, `T=--file host/docker/secrets/tokens.txt`):

```bash
uv run python -m cr_host.tokens $T list                  # client, hạn, cảnh báo sắp hết hạn
uv run python -m cr_host.tokens $T rotate desktop-01     # token mới; token cũ còn dùng 7 ngày
uv run python -m cr_host.tokens $T revoke desktop-01     # mất hiệu lực ngay, không cần khởi động lại
uv run python -m cr_host.tokens $T prune                 # xóa dòng đã hết hạn
bash host/scripts/make_certs.sh client desktop-01        # chứng chỉ máy khách cho mTLS
CR_TLS_CLIENT_CA=/run/secrets/tls_client_ca docker compose -f host/docker/compose.yaml up -d gateway  # bật mTLS
```

Khi bật mTLS, máy khách cần cả token lẫn chứng chỉ (Cài đặt → Chứng chỉ máy khách: tệp `.crt` và
`.key`). Ứng dụng hiện hạn token ở nút *Kiểm tra kết nối* và cảnh báo khi còn ≤ 14 ngày.

**Quay về mô hình v1** (vẫn còn trong Ollama), chạy trong PowerShell ở thư mục `contract-reviewer`:

```powershell
$env:CR_MODEL = "ct-qwen35-9b-v1"; $env:CR_ADAPTER_VERSION = "v1"
docker compose -f host/docker/compose.yaml up -d --wait gateway   # chỉ tạo lại gateway
```

Quay lại v2: `Remove-Item Env:CR_MODEL, Env:CR_ADAPTER_VERSION` rồi chạy lại lệnh `docker compose` trên.
Hai biến chỉ có tác dụng trong cửa sổ đó; muốn đổi hẳn thì sửa giá trị mặc định trong
`host/docker/compose.yaml`. Ứng dụng không phải cài đặt lại: bộ nhớ đệm câu trả lời tách theo mô
hình nên hợp đồng đã phân tích bằng bản này sẽ được phân tích mới khi dùng bản kia.

**B. Không Docker (đang dùng để phát triển/đánh giá):** Ollama Windows 0.40.25 (đã kiểm SHA-256 và
chữ ký) chỉ nghe `127.0.0.1`, gateway chạy bằng Python:

```bash
OLLAMA_MODELS=host/models/ollama OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1 \
  OLLAMA_NUM_PARALLEL=2 OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 ollama serve
CR_TOKENS_FILE=host/docker/secrets/tokens.txt CR_TLS_CERT=host/docker/secrets/server.crt \
  CR_TLS_KEY=host/docker/secrets/server.key CR_MODEL=ct-qwen35-9b-v2 CR_ADAPTER_VERSION=v2 uv run python -m cr_host
```

Trong ứng dụng: Cài đặt → địa chỉ `https://127.0.0.1:8443`, chứng chỉ CA `host/docker/secrets/ca.crt`,
token vừa tạo (lưu trong Windows Credential Manager). Mô hình nằm ở `host/models/ollama/` (tải bằng
`host/scripts/prepare_models.py`, kiểm sha256 từng tệp). Nguồn và giấy phép:
[docs/dependencies.md](docs/dependencies.md).

### Dữ liệu, đánh giá và fine-tune (Module 6, 8)

```bash
uv run python tools/build_law_articles.py --check   # so nguyên văn điều luật với CSDL quốc gia
uv run python tools/build_law_full.py --sources <thư mục> --check  # đối chiếu toàn văn 4 luật (xem đầu tệp)
uv run python tools/make_dataset.py                 # data/eval (30 HĐ có nhãn) + data/sft (≈2.200 mẫu)
uv run python tools/eval.py --fake                  # kiểm công cụ đánh giá, không cần GPU
uv run python tools/eval.py --ca host/docker/secrets/ca.crt --client-id <id> --token-file <tệp> \
  --out reports/eval.json                           # đánh giá với máy chủ thật
uv run python tools/eval.py --data tests/fixtures/testcases ...  # trên bộ testcase (mô tả: README trong thư mục)
```

Fine-tune QLoRA trong container (mạng tắt khi huấn luyện): xem đầu tệp
`host/finetune/compose.yaml` (tải trọng số theo SHA commit → `train_qlora.py` → `export_ollama.py`
gộp LoRA + GGUF bf16 → `llama-quantize` Q4_K_M → `ollama create`), rồi chạy lại `tools/eval.py`
với `CR_MODEL` mới để so với mô hình nền. Bản đang dùng `ct-qwen35-9b-v2`:
F1 0,80 trên 30 HĐ lối viết khác (`data/eval_v2`), v1 chỉ 0,51 (chi tiết ở `docs/modules.md`).

## Đóng gói

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1              # build + tự kiểm bản .exe
powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Installer   # thêm trình cài đặt
```

Kết quả: `build\dist\ContractReviewer\ContractReviewer.exe` (dạng thư mục, ~160 MB) kèm tệp
SHA-256. Script tự chạy exe với `CR_SMOKE_TEST=1` (mở CSDL, chạy migration, mở hợp đồng mẫu).
`-Installer` dựng thêm `build\installer\ContractReviewer-<phiên bản>-setup.exe` bằng Inno Setup 6
(`winget install JRSoftware.InnoSetup`): cài cho riêng người dùng, không cần quyền quản trị; gỡ cài
đặt giữ lại thư mục dữ liệu. Script tự kiểm luôn trình cài đặt (cài im lặng vào thư mục tạm, chạy
exe đã cài, gỡ). Chưa ký số: Windows SmartScreen có thể cảnh báo. CI có job `package` làm đúng
các bước này.

## Phát triển

```powershell
uv run pytest                          # toàn bộ test (test cần Word tự bỏ qua nếu máy không có)
uv run pytest -m "not word" --cov      # như CI
uv run pytest -m word                  # mở file xuất bằng Microsoft Word thật (Windows)
uv run ruff check . ; uv run ruff format .
uv run python tools/m1_async_demo.py   # demo asyncio.gather + Semaphore (Module 1)
uv run python tools/make_fixtures.py   # sinh lại 3 hợp đồng mẫu hư cấu
uv run python tools/make_testcases.py  # 3 bộ testcase (dịch vụ, lao động, mua bán) x 3 bản, có nhãn
```

Thêm thư viện: `uv add <gói>` (vào đúng package `shared` hoặc `client` bằng `--package`),
rồi ghi nguồn đã xác minh vào [docs/dependencies.md](docs/dependencies.md).

## Cấu trúc

```
shared/src/cr_shared/schemas/   Schema Pydantic dùng chung client–host (document, review, api)
client/src/cr_client/
  concurrency.py                bounded_gather: asyncio.gather + Semaphore
  document_engine/              Module 3: parser, numbering, normalize, segmenter, docx_exporter
  rules/                        Module 4: rule engine (luật cứng), đọc số tiền bằng chữ
  ai_agent/                     Module 4: pipeline, RAG, verifier, merger, HttpHostClient, máy chủ giả
  knowledge.py, assets/         Playbook + điều luật mặc định (JSON)
  storage/                      Module 5: SQLAlchemy models, Alembic migrations, repositories
  services/                     Tầng dịch vụ mà UI gọi tới (review, playbook, settings)
  context.py                    AppContext: mở CSDL + dịch vụ
  ui/                           FluentWindow: Rà soát, Lịch sử, Playbook, Cài đặt; worker QThread
  app.py                        Điểm vào
tests/unit, tests/ui, tests/integration, tests/fixtures/contracts
tools/                          Sinh mẫu, demo, máy chủ giả HTTP, kiểm chứng bằng Word (COM)
host/                           Module 8: gateway FastAPI (cr_host), Docker, scripts, finetune/
packaging/                      PyInstaller spec + build.ps1 (Module 7)
data/                           Dữ liệu tổng hợp sinh ra (không đưa lên Git)
```

## Quy ước nhóm

- Nhánh: `main` luôn xanh CI; làm việc trên `feat/<module>-<việc>`, `fix/<việc>`; gộp bằng PR có
  ít nhất 1 người duyệt.
- Commit: `<loại>(<phạm vi>): <mô tả>` — loại ∈ feat, fix, test, docs, refactor, chore;
  phạm vi ∈ shared, engine, ui, agent, storage, host, ci. Ví dụ: `feat(engine): xuất comment vào ô bảng`.
- Không commit hợp đồng thật, khóa/chứng chỉ, file mô hình (`*.gguf`) — đã chặn trong `.gitignore`.
- Mọi thay đổi `pyproject.toml` phải kèm `uv.lock` (hook `uv lock --check` trong
  `.pre-commit-config.yaml`; cài bằng `uvx pre-commit install`).
- Giấy phép: PySide6-Fluent-Widgets là GPLv3 nên mã nguồn đồ án phát hành theo GPLv3.
