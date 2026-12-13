"""探针缓存表（probe_cache）在 SQLite 上的读写、覆盖与过期清理测试。"""

import pytest
from sqlalchemy.orm import sessionmaker

from app.cache import probe_cache
from app.models.models import UrlProbeCache


@pytest.fixture
def store_db(engine, monkeypatch):
    """把 probe_cache 的会话工厂指向测试引擎，并清空表。"""
    test_session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    monkeypatch.setattr(probe_cache, "SessionLocal", test_session)
    with engine.begin() as conn:
        conn.execute(UrlProbeCache.__table__.delete())
    yield
    with engine.begin() as conn:
        conn.execute(UrlProbeCache.__table__.delete())


@pytest.mark.asyncio
async def test_save_then_load_and_overwrite(store_db):
    url_hash = "a" * 40
    await probe_cache.save_probe_result(url_hash, True, 60)
    assert await probe_cache.load_probe_results([url_hash]) == {url_hash: True}

    # 同一 hash 再写一次应覆盖，不抛主键冲突
    await probe_cache.save_probe_result(url_hash, False, 60)
    assert await probe_cache.load_probe_results([url_hash]) == {url_hash: False}


@pytest.mark.asyncio
async def test_expired_result_ignored_and_purged(store_db):
    url_hash = "b" * 40
    await probe_cache.save_probe_result(url_hash, True, -1)  # 立即过期
    assert await probe_cache.load_probe_results([url_hash]) == {}
    assert probe_cache.purge_expired() == 1
    assert probe_cache.purge_expired() == 0
