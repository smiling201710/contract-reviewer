"""Gateway của máy chủ suy luận nội bộ (Module 8).

Đứng giữa ứng dụng desktop và Ollama: xác thực token, giới hạn hàng đợi, dựng prompt theo
``prompt_version``, gọi Ollama với JSON schema của từng task, kiểm tra kết quả bằng Pydantic
và trả về theo API v1 (``cr_shared.schemas``). Không ghi nội dung yêu cầu/phản hồi vào log,
không lưu hội thoại, không cache nội dung.
"""

__version__ = "0.1.0"
