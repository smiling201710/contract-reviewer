"""Ứng dụng desktop Contract Reviewer."""

import os

__version__ = "0.1.0"

# Hợp đồng là tài liệu nội bộ: không bao giờ gửi vết chạy của LangGraph/LangChain ra dịch vụ
# ngoài (LangSmith), kể cả khi máy người dùng có sẵn biến môi trường bật tracing. Đặt trước khi
# bất kỳ module nào của LangGraph được import.
for _var in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"):
    os.environ[_var] = "false"
for _var in ("LANGSMITH_API_KEY", "LANGCHAIN_API_KEY", "LANGSMITH_ENDPOINT", "LANGCHAIN_ENDPOINT"):
    os.environ.pop(_var, None)
