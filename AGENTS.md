# Agent Hot News

AI 驱动的多源热点新闻实时检测与聚合展示系统。

## 技术栈

- **后端**：Python 3.12 + FastAPI + SQLAlchemy + APScheduler
- **数据库**：PostgreSQL 17 + pgvector（向量存储 + 链接探测结论缓存）
- **AI**：OpenAI Embedding + GPT-4o-mini / 兼容 Ollama
- **前端**：React 18 + TypeScript + Tailwind CSS + Vite + SWR
- **部署**：Docker Compose 全容器化（PostgreSQL + Backend + Frontend）

## 关键目录

- `backend/app/` — FastAPI 后端（`main.py` 入口，`api/v1/` 路由，`collectors/` 采集器，`ai_pipeline/` AI 处理）
- `backend/requirements.txt` — 后端全量依赖（含 pytest，可在容器内跑测试）
- `frontend/src/` — React 前端（`pages/` 页面，`hooks/` SWR + SSE，`components/` UI）
- `docs/` — 需求与代码审查文档

## 启动

```bash
./start.sh            # 全量 docker compose up -d --build，后端 http://localhost:51180
./start.sh -f         # 前台模式，Ctrl+C 停止

# 等价手动
docker compose up -d --build
docker compose logs -f backend
```

## 重要约定

- 缓存只用 PostgreSQL：来源链接可浏览性结论存 `url_probe_cache`（UNLOGGED 表，sha1 主键，成功 24h / 失败 2h，每日清理过期行），内存字典是快路径；首页列表不做响应缓存。不要重新引入 Redis。
- 前端 nginx 的 `/api` 反代必须用 `resolver 127.0.0.11` + 变量 `proxy_pass http://$backend_upstream` 动态解析后端，不能写死 `http://backend:8000`：后端容器重建会换 IP，nginx 只在启动时解析一次域名，不重启 frontend 就会持续 502（前端显示「加载数据失败」）。
- PostgreSQL + pgvector 存储向量嵌入，支持 HNSW 索引加速相似度搜索。
- 知乎热榜走 `api.zhihu.com/topstory/hot-lists/total`（匿名可访问）；老的 `www.zhihu.com/api/v3/feed/topstory/hot-lists/total` 要登录态，`cookie.zhihu.txt` 里的 `z_c0` 一过期就 401 `ERR_TICKET_NOT_EXIST`，且附上过期 cookie 反而必失败，故采集器默认不发 cookie（需要时在 source.config 开 `use_cookie`）。
- **前端是生产构建**：`frontend/Dockerfile` 多阶段（`npm run build` → nginx 托管 `dist/` + 反代 `/api`）。
  改前端代码或改 `READ_TOKEN` 后必须重建，`docker compose restart frontend` 无效：
  `docker compose build frontend && docker compose up -d frontend`。读令牌在构建期烧进 JS
  产物（compose `build.args` 传 `VITE_READ_TOKEN`），写令牌绝不注入。
- 后端代码改动 `docker compose restart backend` 即可（源码挂载进容器），`.env` 改动必须 `docker compose up -d`。
- 新增采集器需继承 `app.collectors.base.BaseCollector`。
- 管理后台路由：`/admin`。
- 修改后自动化测试校验，BUG修改完补充TEST避免再出现
