"""url_probe 的 SSRF 过滤与兜底逻辑测试。"""

import asyncio

import pytest

from app.utils import url_probe


class TestHostAllowed:
    @pytest.mark.asyncio
    async def test_loopback_rejected(self):
        assert not await url_probe._host_allowed("127.0.0.1")
        assert not await url_probe._host_allowed("::1")

    @pytest.mark.asyncio
    async def test_private_and_link_local_rejected(self):
        assert not await url_probe._host_allowed("192.168.31.165")
        assert not await url_probe._host_allowed("10.0.0.1")
        assert not await url_probe._host_allowed("169.254.169.254")

    @pytest.mark.asyncio
    async def test_public_ip_allowed(self):
        assert await url_probe._host_allowed("1.1.1.1")
        assert await url_probe._host_allowed("8.8.8.8")

    @pytest.mark.asyncio
    async def test_empty_host_rejected(self):
        assert not await url_probe._host_allowed("")


class TestProbeGuard:
    @pytest.mark.asyncio
    async def test_probe_blocks_private_targets(self):
        # 命中内网过滤时不发请求，直接判不可浏览
        assert await url_probe._probe("http://127.0.0.1:8000/") is False
        assert await url_probe._probe("http://169.254.169.254/latest/meta-data/") is False


class TestProbeStoreCache:
    class FakeStore:
        def __init__(self):
            self.data = {}
            self.ttls = {}

        async def load(self, hashes):
            return {h: self.data[h] for h in hashes if h in self.data}

        async def save(self, url_hash, browsable, ttl):
            self.data[url_hash] = browsable
            self.ttls[url_hash] = ttl

    @pytest.fixture(autouse=True)
    def _clean_memory_cache(self):
        url_probe._cache.clear()
        url_probe._warming.clear()
        yield
        url_probe._cache.clear()
        url_probe._warming.clear()

    @pytest.mark.asyncio
    async def test_result_written_to_store(self, monkeypatch):
        fake = self.FakeStore()
        monkeypatch.setattr(url_probe, "load_probe_results", fake.load)
        monkeypatch.setattr(url_probe, "save_probe_result", fake.save)

        async def ok_probe(url):
            return True

        monkeypatch.setattr(url_probe, "_probe", ok_probe)

        url = "https://example.com/ok"
        assert await url_probe.is_browsable(url) is True

        key = url_probe._url_hash(url)
        assert fake.data[key] is True
        assert fake.ttls[key] == url_probe.OK_TTL

    @pytest.mark.asyncio
    async def test_store_hit_skips_probe_after_restart(self, monkeypatch):
        """内存缓存清空（模拟重启）后应命中 PG 缓存表，不再发起网络探测。"""
        fake = self.FakeStore()
        monkeypatch.setattr(url_probe, "load_probe_results", fake.load)
        monkeypatch.setattr(url_probe, "save_probe_result", fake.save)

        calls = []

        async def false_probe(url):
            calls.append(url)
            return False

        monkeypatch.setattr(url_probe, "_probe", false_probe)

        url = "https://example.com/dead"
        assert await url_probe.is_browsable(url) is False
        key = url_probe._url_hash(url)
        assert fake.data[key] is False
        assert fake.ttls[key] == url_probe.FAIL_TTL

        url_probe._cache.clear()
        assert await url_probe.is_browsable(url) is False
        assert calls == [url]  # 第二轮走 PG 缓存，未再探测

    @pytest.mark.asyncio
    async def test_get_probe_cache_reads_store_without_probing(self, monkeypatch):
        fake = self.FakeStore()
        fake.data[url_probe._url_hash("https://example.com/dead")] = False
        monkeypatch.setattr(url_probe, "load_probe_results", fake.load)
        monkeypatch.setattr(url_probe, "save_probe_result", fake.save)

        async def must_not_probe(url):
            raise AssertionError("缓存命中时不应发起探测")

        monkeypatch.setattr(url_probe, "_probe", must_not_probe)

        result = await url_probe.get_probe_cache(
            ["https://example.com/dead", "tianapi://douyinhot"]
        )
        assert result == {"https://example.com/dead": False}

    @pytest.mark.asyncio
    async def test_store_failure_degrades_to_memory(self, monkeypatch):
        """PG 缓存不可用时不能影响探测结果，只降级为纯内存。"""

        async def broken_load(hashes):
            raise RuntimeError("db down")

        async def broken_save(url_hash, browsable, ttl):
            raise RuntimeError("db down")

        monkeypatch.setattr(url_probe, "load_probe_results", broken_load)
        monkeypatch.setattr(url_probe, "save_probe_result", broken_save)

        async def ok_probe(url):
            return True

        monkeypatch.setattr(url_probe, "_probe", ok_probe)

        url = "https://example.com/degraded"
        assert await url_probe.is_browsable(url) is True
        # 内存快路径仍生效，不再重复探测
        assert await url_probe.is_browsable(url) is True

    @pytest.mark.asyncio
    async def test_warm_probes_in_background_and_dedupes(self, monkeypatch):
        calls = []

        async def fake_browsable(url):
            calls.append(url)
            return True

        monkeypatch.setattr(url_probe, "is_browsable", fake_browsable)

        url_probe.warm(["https://example.com/a"])
        url_probe.warm(["https://example.com/a"])  # 同一 URL 不重复排队
        await asyncio.sleep(0.01)

        assert calls == ["https://example.com/a"]
        assert url_probe._warming == set()


class TestTrustedHosts:
    @pytest.fixture(autouse=True)
    def _clean_memory_cache(self):
        url_probe._cache.clear()
        yield
        url_probe._cache.clear()

    def test_is_trusted_url(self):
        assert url_probe.is_trusted_url("https://www.zhihu.com/question/1")
        assert url_probe.is_trusted_url("https://zhuanlan.zhihu.com/p/1")
        assert url_probe.is_trusted_url("https://zhihu.com/question/1")
        # 只认完整域名后缀，防 evilzhihu.com 之类误命中
        assert not url_probe.is_trusted_url("https://evilzhihu.com/question/1")
        assert not url_probe.is_trusted_url("https://zhihu.com.evil.com/q/1")
        assert not url_probe.is_trusted_url("tianapi://zhihu.com/x")

    @pytest.mark.asyncio
    async def test_zhihu_skips_probe_and_overwrites_stale_false(self, monkeypatch):
        """知乎对机房 IP 返回 403，但浏览器可打开：不能探测，且要覆盖旧的 false 结论。"""
        fake = TestProbeStoreCache.FakeStore()
        monkeypatch.setattr(url_probe, "load_probe_results", fake.load)
        monkeypatch.setattr(url_probe, "save_probe_result", fake.save)

        async def must_not_probe(url):
            raise AssertionError("白名单域名不应发起探测")

        monkeypatch.setattr(url_probe, "_probe", must_not_probe)

        url = "https://www.zhihu.com/question/2104704747362054197"
        key = url_probe._url_hash(url)
        fake.data[key] = False  # 修复前遗留的失败结论

        assert await url_probe.is_browsable(url) is True
        assert fake.data[key] is True

        # 即使 PG 缓存仍是旧值，详情接口读缓存也必须返回可浏览
        fake.data[key] = False
        url_probe._cache.clear()
        assert await url_probe.get_probe_cache([url]) == {url: True}

    @pytest.mark.asyncio
    async def test_get_probe_cache_trusted_wins_over_cached_false(self, monkeypatch):
        url_probe._cache["https://www.zhihu.com/question/2"] = (False, float("inf"))

        async def must_not_probe(url):
            raise AssertionError("白名单域名不应发起探测")

        monkeypatch.setattr(url_probe, "_probe", must_not_probe)

        assert await url_probe.get_probe_cache(
            ["https://www.zhihu.com/question/2"]
        ) == {"https://www.zhihu.com/question/2": True}


class TestHelpers:
    def test_is_browser_url(self):
        assert url_probe.is_browser_url("https://example.com/a")
        assert url_probe.is_browser_url("http://example.com/a")
        assert not url_probe.is_browser_url("tianapi://douyinhot")
        assert not url_probe.is_browser_url("")
        assert not url_probe.is_browser_url(None)

    def test_bing_fallback_encodes_title(self):
        url = url_probe.bing_fallback("a b&c")
        assert url.startswith("https://www.bing.com/search?q=")
        assert " " not in url and "&c" not in url
