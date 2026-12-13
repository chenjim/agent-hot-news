"""新增 url_probe_cache（UNLOGGED），替代 Redis 的链接可浏览性结论缓存。

Revision ID: 006
Revises: 005

UNLOGGED：不写 WAL，写入开销接近内存缓存；崩溃恢复后表自动清空，
对「丢了重新探测」的缓存数据无影响。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "006"
down_revision: Union[str, None] = "005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text(
        """
        CREATE UNLOGGED TABLE IF NOT EXISTS url_probe_cache (
            url_hash   VARCHAR(40) PRIMARY KEY,
            browsable  BOOLEAN NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL
        )
        """
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_url_probe_cache_expires_at "
        "ON url_probe_cache (expires_at)"
    ))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS url_probe_cache"))
