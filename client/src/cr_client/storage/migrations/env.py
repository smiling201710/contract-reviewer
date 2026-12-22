"""Môi trường Alembic: dùng engine do ứng dụng truyền vào (``Config.attributes["engine"]``)."""

from alembic import context
from cr_client.storage.models import Base

config = context.config
target_metadata = Base.metadata


def run_migrations_online() -> None:
    engine = config.attributes["engine"]
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,  # SQLite không ALTER được cột: Alembic chép bảng
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    raise RuntimeError("Ứng dụng chỉ chạy migration trực tiếp trên cơ sở dữ liệu.")
run_migrations_online()
