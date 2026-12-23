# Xác minh nguồn tài nguyên

Nguyên tắc: chỉ tải từ kho chính thức (PyPI, GitHub của chính tác giả/tổ chức), kiểm tra người
phát hành trước khi thêm, khóa phiên bản kèm mã băm, và không nhận bản vừa phát hành.

## Cơ chế bảo vệ

| Cơ chế | Ở đâu | Chống lại |
|---|---|---|
| `uv.lock` có sha256 cho từng file wheel/sdist; CI chạy `uv sync --locked` | `uv.lock`, CI | File bị thay trên đường tải; môi trường lệch giữa các máy |
| `exclude-newer = "2026-12-12T00:00:00Z"` | `pyproject.toml` `[tool.uv]` | Bản độc hại mới đẩy lên PyPI (thường bị phát hiện và gỡ trong vài ngày). Ví dụ: ruff 0.17.8 (ra 17/12/2026) bị loại, dùng 0.17.7. Nâng mốc này có chủ đích khi cập nhật thư viện |
| GitHub Action ghim theo SHA commit của tag phát hành | `.github/workflows/ci.yml` | Tag bị dời sang commit khác |
| `permissions: contents: read`, `persist-credentials: false` | CI | Workflow lạm quyền token |
| Hook pre-commit là `repo: local` gọi ruff đã khóa | `.pre-commit-config.yaml` | Tải mã hook từ kho ngoài |

## Thư viện Python (đã khóa trong uv.lock, tra ngày 20/12/2026 qua PyPI JSON API)

| Gói | Phiên bản | Giấy phép | Kho mã / người phát hành | Dùng cho |
|---|---|---|---|---|
| pydantic (+ pydantic-core 2.50.5) | 2.14.4 | MIT | github.com/pydantic/pydantic — tổ chức Pydantic | Schema dùng chung, kiểm tra JSON mô hình trả về |
| PySide6 (+ shiboken6, Addons, Essentials) | 6.12.1 | LGPL-3.0 / GPL | code.qt.io/pyside — The Qt Company (Qt for Python) | Giao diện |
| PySide6-Fluent-Widgets | 1.11.3 | **GPLv3** | github.com/zhiyiYo/PyQt-Fluent-Widgets — tác giả zhiyiYo | FluentWindow, thẻ, InfoBar |
| PySideSix-Frameless-Window | 0.8.2 | LGPLv3 | github.com/zhiyiYo/PyQt-Frameless-Window — cùng tác giả | Phụ thuộc của Fluent-Widgets |
| darkdetect | 0.8.0 | BSD-3 | github.com/albertosottile/darkdetect | Phụ thuộc của Fluent-Widgets |
| pywin32 | 312 | PSF | github.com/mhammond/pywin32 | Phụ thuộc Windows của frameless-window |
| python-docx | 1.2.0 | MIT | github.com/python-openxml/python-docx | Đọc .docx, `add_comment` |
| lxml | 6.2.1 | BSD-3 | github.com/lxml/lxml | XPath trên OOXML (numbering, comment range) |
| typing-inspection | 0.4.5 | MIT | github.com/pydantic/typing-inspection — tổ chức Pydantic | Phụ thuộc của pydantic |
| typing-extensions | 4.16.0 | PSF-2.0 | github.com/python/typing_extensions | Phụ thuộc của pydantic |
| httpx (+ httpcore 1.0.9, h11 0.16.0, anyio 4.16.0, idna 3.22, certifi 2026.11.20) | 0.29.0 | BSD-3 | github.com/encode/httpx — tổ chức Encode | HttpHostClient: HTTP/TLS tới máy chủ nội bộ, timeout, CA riêng |
| rapidfuzz | 3.14.7 | MIT | github.com/rapidfuzz/RapidFuzz — Max Bachmann | Kiểm chứng trích dẫn (khớp mờ), so tên các bên |
| platformdirs | 4.14.10 | MIT | github.com/tox-dev/platformdirs — tổ chức tox-dev | Thư mục dữ liệu `%LOCALAPPDATA%\ContractReviewer` |
| keyring (+ jaraco-classes 3.4.0, jaraco-context 6.1.2, jaraco-functools 4.6.0, more-itertools 11.2.1, pywin32-ctypes 0.2.3) | 25.7.0 | MIT | github.com/jaraco/keyring — Jason R. Coombs | Lưu token máy chủ trong Windows Credential Manager |
| SQLAlchemy | 2.1.10 | MIT | github.com/sqlalchemy/sqlalchemy — tổ chức SQLAlchemy | ORM cho SQLite |
| alembic (+ Mako 1.4.3, MarkupSafe 3.0.4) | 1.20.1 | MIT | github.com/sqlalchemy/alembic — tổ chức SQLAlchemy | Migration lược đồ CSDL |
| sqlite-vec | 0.1.9 | MIT / Apache-2.0 | github.com/asg017/sqlite-vec — Alex Garcia | Tìm vector (cosine) ngay trong SQLite |
| pytest | 9.2.0 | MIT | github.com/pytest-dev/pytest | Kiểm thử (nhóm dev) |
| pytest-qt | 4.5.0 | MIT | github.com/pytest-dev/pytest-qt | Kiểm thử giao diện (nhóm dev) |
| pytest-cov / coverage | 7.1.0 / 7.18.0 | MIT / Apache-2.0 | github.com/pytest-dev/pytest-cov, github.com/coveragepy/coveragepy | Độ phủ (nhóm dev) |
| ruff | 0.17.7 | MIT | github.com/astral-sh/ruff — Astral | Lint + định dạng (nhóm dev) |

Lưu ý:
- **sqlite-vec** là bản trước 1.0: metadata trên PyPI còn ghi "TODO" và gói chưa có attestation.
  Đã kiểm chéo: README của kho asg017/sqlite-vec trỏ tới đúng gói `sqlite-vec` trên PyPI, workflow
  `release.yaml` của kho tự upload bằng twine, và tag v0.1.9 trùng ngày phát hành với bản trên PyPI
  (31/03/2026). Mã băm sha256 đã khóa trong `uv.lock`. Nếu bỏ được thì pipeline vẫn chạy (chỉ dùng BM25).
- **rapidfuzz 4.0.1** ra sau mốc `exclude-newer` nên uv tự loại; dùng 3.14.7.
- Gói Module 4–5 đều tra ngày 20/12/2026 qua PyPI JSON API và GitHub API (đúng người phát hành, kho
  chính chủ). Thử lại khi máy chủ bận do `host_client` tự viết (không dùng tenacity trực tiếp).
- Gói `PySide6` đầy đủ kéo theo `PySide6-Addons` (gồm QtWebEngine, ~100 MB+). Khi đóng gói
  (Module 7) cân nhắc chỉ dùng `PySide6-Essentials` nếu Fluent-Widgets không cần Addons.
- Fluent-Widgets là GPLv3: đồ án công bố mã nguồn theo GPLv3 là phù hợp; nếu muốn đóng mã thì phải
  mua giấy phép thương mại hoặc bỏ thư viện này.

## LangGraph cho AI Agent (thêm 20/12/2026)

Quyết định ngày 20/12/2026: Module 4 chuyển sang AI Agent bằng LangGraph (đồ thị rà soát có
`interrupt`/checkpoint + agent hỏi đáp gọi công cụ). `uv add --package cr-client "langgraph>=1.3,<2"
"langgraph-checkpoint-sqlite>=3"` kéo thêm 28 gói. Tra ngày 20/12/2026:

| Gói | Phiên bản | Kiểm chứng nguồn |
|---|---|---|
| langgraph, langgraph-checkpoint, langgraph-checkpoint-sqlite, langgraph-prebuilt, langgraph-sdk | 1.3.2, 4.3.2, 3.2.0, 1.1.3, 0.4.16 | Không có attestation trên PyPI; mỗi bản có GitHub Release trong `langchain-ai/langgraph` do `github-actions[bot]` tạo cùng ngày đăng PyPI |
| langchain-core | 1.9.4 | Như trên, Release `langchain-core==1.9.4` trong `langchain-ai/langchain` (10/12/2026) |
| langchain-protocol | 0.0.22 | Như trên, Release trong `langchain-ai/agent-protocol` (19/11/2026) |
| langsmith | 0.16.12 | Attestation: `langchain-ai/langsmith-python`, workflow `publish-pypi.yml` |
| httpx2, httpcore2 | 2.18.1 | Attestation: `pydantic/httpx2`, `publish.yml` (tác giả Tom Christie) |
| meteorjson | 3.13.0 | Attestation: `trailofbits/meteorjson`, `artifact.yaml`. Bản tách tạm thời của orjson, Trail of Bits cam kết bảo trì đến **31/05/2027**; phát hành 09/12/2026 |
| aiosqlite, charset-normalizer, jsonpatch, jsonpointer, ormsgpack, requests, tenacity, truststore, urllib3, uuid-utils, websockets, xxhash | xem uv.lock | Attestation trỏ đúng kho chính chủ của từng dự án |
| pyyaml 6.0.4, zstandard 0.26.0, distro 1.9.0 | | Không có attestation; có Release trên GitHub chính chủ (yaml/pyyaml, indygreg/python-zstandard, python-distro/distro) cùng thời điểm |
| sniffio 1.3.1, requests-toolbelt 1.0.0 | | Bản cũ (2023–2024), có tag trên kho chính chủ |

Lưu ý: LangSmith là dịch vụ theo dõi của LangChain; chỉ gửi dữ liệu khi bật `LANGSMITH_TRACING`
và có API key. Ứng dụng sẽ ép `LANGSMITH_TRACING=false` khi khởi động và có test kiểm.

## Gateway máy chủ suy luận (package `host`, thêm 20/12/2026)

| Gói | Phiên bản | Kiểm chứng nguồn |
|---|---|---|
| fastapi | 0.168.0 | Không có attestation; GitHub Release `fastapi/fastapi` 0.168.0 do CI tạo ngày 11/12/2026 (trùng PyPI) |
| starlette, uvicorn | 1.10.0, 0.56.0 | Attestation: `Kludex/starlette`, `Kludex/uvicorn` (`publish.yml`) |
| click | 8.5.1 | Attestation: `pallets/click` (`publish.yaml`) |
| annotated-doc | 0.0.7 | GitHub Release `fastapi/annotated-doc` (CI, 18/11/2026) |
| opentelemetry-api | 1.46.1 | GitHub Release `open-telemetry/opentelemetry-python` v1.46.1 (CI, 04/12/2026). FastAPI chỉ phụ thuộc phần API (no-op); SDK/exporter chỉ có ở extra `standard`/`opentelemetry`, **không cài** nên gateway không gửi dữ liệu đo đạc đi đâu |

## Mô hình cho máy chủ suy luận (ứng viên spike S3)

Tải bằng `host/scripts/prepare_models.py` từ thư viện chính thức của Ollama (`registry.ollama.ai`),
lưu theo đúng cấu trúc kho của Ollama ở `host/models/ollama/` (không đưa lên Git). Registry lưu theo
mã băm nội dung: script kiểm sha256 của từng tệp với digest trong manifest trước khi nhận.

| Mô hình (Ollama) | Gốc (Hugging Face) | Giấy phép | Dung lượng | Ghi chú |
|---|---|---|---|---|
| `qwen3.5:9b` | Qwen/Qwen3.5-9B (27/02/2026) | Apache-2.0 | 6,55 GB | 201 ngôn ngữ, gọi công cụ; Qwen không phát hành GGUF chính thức nên dùng bản Ollama |
| `gemma4:12b` | google/gemma-4-12B-it (23/05/2026) | Apache-2.0 | 8,02 GB | >140 ngôn ngữ, agentic; Google có GGUF QAT q4_0 chính thức (6,98 GB) để đối chiếu |
| `ministral-3:8b` | mistralai/Ministral-3-8B-Instruct-2512 | Apache-2.0 | 6,02 GB | Function calling gốc; danh sách ngôn ngữ không ghi tiếng Việt |
| `bge-m3` | BAAI/bge-m3 | MIT | 1,16 GB | Embedding đa ngôn ngữ (>100 ngôn ngữ) |
| `qwen3-embedding:0.6b` | Qwen/Qwen3-Embedding-0.6B | Apache-2.0 | 0,64 GB | Embedding đa ngôn ngữ, so sánh với bge-m3 |

Trọng số gốc (safetensors) để fine-tune QLoRA chỉ tải sau khi spike S3 chọn xong mô hình, và
luôn tải theo **SHA commit** (không theo nhánh `main`), chỉ lấy `*.safetensors`/cấu hình/tokenizer,
`trust_remote_code=False` (tra Hugging Face API ngày 20/12/2026; cả ba không bị khóa truy cập):

| Repo chính thức | SHA commit ghim | Kiến trúc |
|---|---|---|
| `Qwen/Qwen3.5-9B` | `c202236235762e1c871ad0ccb60c8ee5ba337b9a` | Qwen3_5ForConditionalGeneration |
| `google/gemma-4-12B-it` | `43c9d014b231474fa7212dbb48a762566c2b255d` | Gemma4UnifiedForConditionalGeneration |
| `mistralai/Ministral-3-8B-Instruct-2512` | `d2ff65a33fc5f72d77a65a2bc366feefd44ca320` | Mistral3ForConditionalGeneration |

## Môi trường fine-tune QLoRA (`host/finetune`, thêm 20/12/2026)

| Thành phần | Phiên bản | Nguồn và kiểm chứng |
|---|---|---|
| Image `pytorch/pytorch` | 2.14.1-cuda12.6-cudnn9-runtime | Tổ chức chính thức `pytorch` trên Docker Hub; digest `sha256:1262abc856a428933c0477b4be87079173a0b087b7691c47fcb396b7b5775c56` đối chiếu giữa Docker Hub và `registry-1.docker.io`. Chọn CUDA 12.6 vì driver 560.94 của máy host hỗ trợ tối đa 12.6; Python 3.12 (kiểm trong Dockerfile) |
| transformers, peft, trl, bitsandbytes, datasets, accelerate, gguf… | xem `host/finetune/requirements.txt` | PyPI, khóa kèm hash (`uv pip compile --generate-hashes`, cùng mốc `exclude-newer`); cài `--no-deps --require-hashes` rồi `pip check`. Không đưa torch/CUDA của PyPI vào (bản PyPI dùng CUDA 13, xung đột với image) |
| llama.cpp (chỉ `convert_lora_to_gguf.py`) | tag `b13171` (11/12/2026) | GitHub `ggml-org/llama.cpp`, bản phát hành do `github-actions[bot]` tạo; Dockerfile lấy theo SHA commit `88405c1afe4557e6e90e078650d94d61a3a568aa`. Đã kiểm bản này có đăng ký `Qwen3_5ForConditionalGeneration` và `Gemma4UnifiedForConditionalGeneration` |

Huấn luyện chạy với `network_mode: none` và `HF_HUB_OFFLINE=1`; chỉ bước `download` có mạng.

## Đóng gói ứng dụng (thêm 20/12/2026)

| Gói | Phiên bản | Ghi chú |
|---|---|---|
| pyinstaller | 6.22.3 | Nhóm phụ thuộc `build` trong `uv.lock` (PyPI, tổ chức `pyinstaller`); GPLv2 kèm ngoại lệ bootloader, không ảnh hưởng giấy phép ứng dụng |
| pyinstaller-hooks-contrib, altgraph, pefile | 2026.11, 0.17.5, 2024.8.26 | Phụ thuộc của PyInstaller |

## Dữ liệu pháp luật (Module 6, kiểm ngày 20/12/2026)

| Văn bản | Nguồn | Tình trạng đã kiểm |
|---|---|---|
| Luật Thương mại 36/2005/QH11 | Cơ sở dữ liệu quốc gia về VBPL (Bộ Tư pháp), API `vbpl-bientap-gateway.moj.gov.vn` (ItemID 26117); trang đọc: `phapluat.gov.vn/legal-documents/26117` | "Hết hiệu lực một phần". **Chương VII (Điều 292–319, gồm 294, 300, 301, 302, 306) bị bãi bỏ từ 01/01/2028** theo khoản 11 Điều 1 và khoản 2 Điều 5 Luật 27/2026/QH16; HĐ giao kết trước ngày đó vẫn áp dụng luật tại thời điểm giao kết (khoản 1 Điều 6) |
| Bộ luật Dân sự 91/2015/QH13 | như trên, ItemID 95942 | "Còn hiệu lực" |
| Bộ luật Lao động 45/2019/QH14 | như trên, ItemID 139264 | "Hết hiệu lực một phần" (Luật 52/2026/QH16 bãi bỏ Điều 215, 216, khoản 3 Điều 92 từ 01/03/2027). Điều 21: đổi tên cơ quan ở khoản 5; Điều 25, 26, 36, 105 không bị sửa |
| Luật 27/2026/QH16 (thông qua 13/11/2026) | PDF văn bản có chữ ký đăng tại `bcy.gov.vn` (Ban Cơ yếu Chính phủ) | Đọc trực tiếp Điều 1 khoản 11, Điều 5, Điều 6 |
| Luật 52/2026/QH16 (thông qua 21/11/2026) | PDF tại `bcy.gov.vn` | Đọc danh sách điều được sửa đổi/bãi bỏ trong Điều 1 |

24 điều trích lục (`law_articles.json`) sinh lại bằng `tools/build_law_articles.py`; toàn văn bốn luật
(`law_full.json`, 1.473 điều) sinh bằng `tools/build_law_full.py`, đối chiếu ngày 22/12/2026:

| Luật | Văn bản dùng làm lời văn | Số điều (đã bãi bỏ) |
|---|---|---|
| Thương mại 2005 | VBHN 113/VBHN-VPQH ngày 27/08/2025 (Công báo) | 324 (23) |
| Dân sự 2015 | CSDL quốc gia, đối chiếu Công báo 1243–1246 ngày 28/12/2015 | 689 (0) |
| Lao động 2019 | VBHN 18/VBHN-VPQH ngày 12/02/2026 (Công báo) | 220 (0) |
| Sở hữu trí tuệ 2005 | VBHN 160/2026/VBHN-LQ-VPQH ngày 29/09/2026; riêng Điều 199, 200, 216, 218 lấy từ VBHN 67/VBHN-VPQH vì bản 160 đã in lời văn của Luật 11/2026/QH16, tới 01/03/2027 mới có hiệu lực | 240 (15) |

Sửa đổi chưa có hiệu lực, đã ghi vào `amended_from`/`effective_to`: Luật 27/2026/QH16 (LTM, 01/07/2027 và
01/01/2028), 52/2026/QH16 (BLLĐ, 01/03/2027), 61/2026/QH16 và 11/2026/QH16 (SHTT, 01/03/2027). Tới các ngày
đó phải dựng lại dữ liệu từ văn bản hợp nhất mới. Chưa phản ánh nghị quyết của Chính phủ tạm thời điều chỉnh
quy định của luật (vd 66.17/2026/NQ-CP) vì chưa đọc được văn bản chính thức.

## Phần mềm máy chủ (Windows)

| Thành phần | Phiên bản | Nguồn và kiểm chứng |
|---|---|---|
| Docker Desktop | 4.103.0 | `desktop.docker.com`; chữ ký Authenticode hợp lệ, người ký `CN=Docker Inc` (DigiCert Trusted G4 Code Signing). SHA-256 trình cài đã tải: `F4466956220AFA71A3FAABA6EE37B695DBA9EC5E26F8E59081556F107DD9F81A` |
| WSL | ≥ 2.1.5 (Docker yêu cầu) | `wsl --install --web-download` lấy bản phát hành từ GitHub `microsoft/WSL` |
| Ollama (image) | 0.40.25 (19/12/2026) | Image chính thức `ollama/ollama`, ghim digest `sha256:d77166071334b4e4f1047054cbf9492e444b2d34dcd4b4dea571ef3aeeed896d` trong `host/docker/compose.yaml` (digest đối chiếu giữa Docker Hub và `registry-1.docker.io`) |
| Ollama (Windows, chạy trực tiếp khi chưa có Docker) | 0.40.25 | `ollama-windows-amd64.zip` từ GitHub Release `ollama/ollama` (do `github-actions[bot]` phát hành). SHA-256 `200af8fb0c11526e1f35fff6302edd18908e571da77d30a228eeed49a73b0ec1` khớp cả digest GitHub lẫn `sha256sum.txt` của bản phát hành; `ollama.exe` có chữ ký Authenticode hợp lệ của `CN=Ollama Inc.` (DigiCert G5 CS ECC SHA384 2021 CA1). Giải nén ở `F:\host-setup\ollama-0.40.25`, chạy với `OLLAMA_HOST=127.0.0.1:11434`, `OLLAMA_NO_CLOUD=1` |
| python:3.12-slim (image gateway) | — | Ghim digest `sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14`; gói Python cài bằng `pip --require-hashes` từ `host/docker/requirements.txt` (sinh bằng `uv export`) |

Cài đặt: `host/scripts/install_host_windows.ps1` (chạy bằng quyền quản trị: `-Step wsl` → khởi động
lại → `-Step docker` → `-Step check`). Chương trình và dữ liệu WSL của Docker đặt ở ổ F: vì ổ C:
còn ít chỗ trống.

## GitHub Actions

| Action | Tag | SHA ghim | Chủ sở hữu |
|---|---|---|---|
| actions/checkout | v7.0.1 | `3d3c42e5aac5ba805825da76410c181273ba90b1` | Tổ chức `actions` (GitHub) |
| astral-sh/setup-uv | v10.4.2 | `36300bab3f61b84e19f32b6bd26b7897f3c7e951` | Tổ chức `astral-sh` (đơn vị phát triển uv) |

uv trong CI ghim `0.13.13` (cùng bản trên máy phát triển).

## Công cụ ngoài dự án dùng khi phát triển (không nằm trong ứng dụng)

- Microsoft Word (đã cài sẵn trên máy) qua COM: kiểm chứng file xuất mở được, đối chiếu nhãn đánh
  số (`tools/verify_word.ps1`, `tools/word_labels.ps1`, `tools/word_resave.ps1`).
- Dữ liệu mẫu: 3 hợp đồng **hư cấu** do `tools/make_fixtures.py` sinh ra — không dùng hợp đồng thật.
