import httpx
import json
import re
from typing import List
from urllib.parse import unquote, parse_qs, quote, urlparse
from bs4 import BeautifulSoup
from app.collectors.base import BaseCollector, RawArticle
from app.utils.cookies import load_cookie
from loguru import logger

# 百度榜单页面把热榜数据以 <!--s-data:{...}--> 注释内嵌在 HTML 里，
# 字段结构稳定；而 CSS 类名带构建期哈希（如 category-wrap_YGL2I），
# 每次前端发版都会变，所以优先解析 s-data，CSS 选择器只作兜底。
_S_DATA_RE = re.compile(r"<!--s-data:(.*?)-->", re.S)


class BaiduHotCollector(BaseCollector):
    """Collect hot search list from Baidu (百度热搜)."""

    async def fetch(self) -> List[RawArticle]:
        articles = []
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/135.0.0.0 Safari/537.36"
            ),
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;"
                "q=0.9,image/webp,*/*;q=0.8"
            ),
            "Accept-Language": "zh-CN,zh;q=0.9",
        }

        cookie = load_cookie("baidu")
        if cookie:
            headers["Cookie"] = cookie
        else:
            logger.warning(f"[{self.name}] No cookie.baidu.txt found")

        async with httpx.AsyncClient(
            timeout=30.0, follow_redirects=True
        ) as client:
            try:
                response = await client.get(
                    self.endpoint, headers=headers
                )
                response.raise_for_status()
            except Exception as e:
                raise Exception(
                    f"Baidu hot fetch failed for {self.name}: {e}"
                )

        articles = self._parse_s_data(response.text)
        if articles:
            logger.info(
                f"[{self.name}] Parsed {len(articles)} hot search items (s-data)"
            )
            return articles

        logger.warning(f"[{self.name}] s-data not found, falling back to HTML")
        articles = self._parse_html(response.text)
        logger.info(
            f"[{self.name}] Parsed {len(articles)} hot search items (html)"
        )
        return articles

    def _build_article(
        self,
        title: str,
        url: str,
        summary: str | None,
        raw_hot_score: float,
        rank: int,
    ) -> RawArticle:
        return RawArticle(
            url=url,
            title=title,
            summary=summary,
            source_name=self.name,
            source_url=self.endpoint,
            raw_hot_score=raw_hot_score,
            language=self.extra_config.get("language", "zh"),
            extra={"rank": rank},
        )

    def _parse_s_data(self, text: str) -> List[RawArticle]:
        """解析页面内嵌的 s-data JSON，字段不随 CSS 类名哈希变化。"""
        match = _S_DATA_RE.search(text)
        if not match:
            return []
        try:
            payload = json.loads(match.group(1))
        except (json.JSONDecodeError, AttributeError):
            logger.warning(f"[{self.name}] s-data JSON decode failed")
            return []

        articles: List[RawArticle] = []
        cards = (payload.get("data") or {}).get("cards") or []
        for card in cards:
            for item in card.get("content") or []:
                title = (item.get("word") or item.get("query") or "").strip()
                if not title:
                    continue

                url = (
                    item.get("rawUrl")
                    or item.get("url")
                    or item.get("appUrl")
                    or f"baidu://{self.name}/{quote(title)}"
                )

                raw_hot_score = 0.0
                try:
                    raw_hot_score = float(str(item.get("hotScore", "")).replace(",", ""))
                except ValueError:
                    pass

                # index 从 0 开始，对外排名从 1 开始
                rank = 0
                try:
                    rank = int(item.get("index", 0)) + 1
                except (TypeError, ValueError):
                    pass

                summary = (item.get("desc") or "").strip() or None
                articles.append(
                    self._build_article(title, url, summary, raw_hot_score, rank)
                )
        return articles

    def _parse_html(self, text: str) -> List[RawArticle]:
        """兜底解析 HTML；选择器按类名前缀模糊匹配，忽略哈希后缀。"""
        articles: List[RawArticle] = []
        soup = BeautifulSoup(text, "html.parser")

        cards = soup.select('[class*="category-wrap_"]')
        if not cards:
            logger.warning(f"[{self.name}] No hot cards found")
            return articles

        for idx, card in enumerate(cards):
            try:
                link = card.select_one('a[class*="img-wrapper_"]')
                if not link:
                    continue

                href = link.get("href", "")
                parsed = urlparse(href)
                query = parse_qs(parsed.query)
                title = ""
                if "wd" in query:
                    title = unquote(query["wd"][0])
                if not title:
                    continue

                rank_tag = card.select_one('[class*="index_"]:not([class*="hot-index_"])')
                rank = 0
                if rank_tag:
                    rank_text = rank_tag.get_text(strip=True)
                    m = re.search(r"\d+", rank_text)
                    if m:
                        rank = int(m.group())

                hot_tag = card.select_one('[class*="hot-index_"]')
                raw_hot_score = 0.0
                if hot_tag:
                    hot_text = hot_tag.get_text(strip=True)
                    hot_text = hot_text.replace(",", "").replace(" ", "")
                    try:
                        raw_hot_score = float(hot_text)
                    except ValueError:
                        pass

                # Baidu search URLs are differentiated by the ?wd= query param;
                # _normalize_url() strips the query string, which collapses every
                # search link into the same URL. Use the full href instead.
                article_url = href.strip() if href else f"baidu://{self.name}/{quote(title)}"

                articles.append(
                    self._build_article(title, article_url, None, raw_hot_score, rank)
                )
            except Exception as e:
                logger.warning(
                    f"[{self.name}] Failed to parse card {idx}: {e}"
                )
                continue

        return articles
