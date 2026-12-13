"""链接可浏览性结论的 PostgreSQL 缓存（替代原 Redis 实现）。

表 url_probe_cache 为 UNLOGGED（见迁移 006），写入不产生 WAL。
内存字典仍是 url_probe 的快路径，这里只负责跨进程重启的持久化。
所有异常由调用方静默降级为「无缓存」，缓存故障不影响详情接口。
"""

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable

from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.database import SessionLocal
from app.models.models import UrlProbeCache


def _load_sync(hashes: list[str]) -> Dict[str, bool]:
    now = datetime.now(timezone.utc)
    db = SessionLocal()
    try:
        rows = (
            db.query(UrlProbeCache.url_hash, UrlProbeCache.browsable)
            .filter(
                UrlProbeCache.url_hash.in_(hashes),
                UrlProbeCache.expires_at > now,
            )
            .all()
        )
        return {url_hash: bool(browsable) for url_hash, browsable in rows}
    finally:
        db.close()


async def load_probe_results(hashes: Iterable[str]) -> Dict[str, bool]:
    """批量读取未过期结论；返回 {url_hash: browsable}，未命中的不出现。"""
    hash_list = list(hashes)
    if not hash_list:
        return {}
    return await asyncio.to_thread(_load_sync, hash_list)


def _save_sync(url_hash: str, browsable: bool, ttl: int) -> None:
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl)
    db = SessionLocal()
    try:
        if db.get_bind().dialect.name == "postgresql":
            stmt = pg_insert(UrlProbeCache).values(
                url_hash=url_hash,
                browsable=browsable,
                expires_at=expires_at,
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=[UrlProbeCache.url_hash],
                set_={
                    "browsable": stmt.excluded.browsable,
                    "expires_at": stmt.excluded.expires_at,
                },
            )
            db.execute(stmt)
        else:
            # SQLite 等测试方言没有 ON CONFLICT 复用，退回 ORM merge
            db.merge(
                UrlProbeCache(
                    url_hash=url_hash,
                    browsable=browsable,
                    expires_at=expires_at,
                )
            )
        db.commit()
    finally:
        db.close()


async def save_probe_result(url_hash: str, browsable: bool, ttl: int) -> None:
    """写入/覆盖一条结论，ttl 为秒；过期后读取会自动忽略。"""
    await asyncio.to_thread(_save_sync, url_hash, browsable, ttl)


def purge_expired() -> int:
    """删除过期结论，供每日清理任务调用；返回删除行数。"""
    db = SessionLocal()
    try:
        deleted = (
            db.query(UrlProbeCache)
            .filter(UrlProbeCache.expires_at < datetime.now(timezone.utc))
            .delete(synchronize_session=False)
        )
        db.commit()
        return deleted
    finally:
        db.close()
