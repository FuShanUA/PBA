# Palantir 博客归档

Palantir 官方博客文章的中文归档浏览器，按 Palantir 真实 Medium 标签体系分类，包含 290 篇文章、6 个主分类及各自的二级子分类。

## 在线访问

通过 GitHub Pages 在线访问：

https://fushanua.github.io/PBA/

## 本地运行

```bash
pip install -r requirements.txt
streamlit run app.py
```

也可以在仓库根目录启动本地开发服务。页面会请求 `/api/status` 等接口，因此需要使用 `server.py`：

```bash
python3 server.py --port 8765
```

macOS 下也可以直接双击 `start-local.command`。它会检查本地服务是否可用；服务未运行时自动启动，8765 被无关进程占用时自动改用备用端口。保持弹出的 Terminal 窗口打开即可继续访问；关闭窗口会停止服务，再次双击会自动恢复。

也可以双击 `PalantirArchive.app`。它执行同样的启动逻辑，但不会弹出 Terminal 窗口；桌面上只保留一个 `Palantir博客归档.app`，双击即可启动。

## 全文搜索

顶部搜索框对博客、官网、文档三个来源做全文检索。检索由本地服务提供：`server.py`
暴露 `GET /api/search`，背后是 `data/search.sqlite` 里的 SQLite FTS5 索引，覆盖每个
页面的中英文两个版本，当前 12142 条记录、87MB。

索引文件不入 git，需要在本地生成：

```bash
python3 search_index.py build --full   # 首次全量构建，约两分钟
python3 search_index.py build          # 增量，只重新解析改动过的页面
python3 search_index.py stats          # 查看索引状态
```

点"更新"跑完抓取后会自动做一次增量重建，日常不需要手动维护。

全量重建先写 `data/search.sqlite.build`，提交并 checkpoint 之后才原子替换到
`data/search.sqlite`，因此中途 Ctrl-C 或断电都不会破坏已有索引，服务也不会读到
写了一半的数据库。

中文没有分词，索引把每个汉字切成独立 token，查询时按短语匹配，因此"数据血缘"这类
两三个字的词也能命中正文。结果按来源分面（全部 / 博客 / 官网 / 文档），命中片段里
高亮关键词，点击结果在弹窗中打开对应的本地页面。文档源浏览时工具栏只保留搜索框，
输入关键词即切换到跨来源的结果列表，清空后回到文档浏览器。

部署到 GitHub Pages 时没有后端，搜索自动退回内存中的标题与摘要匹配，仍覆盖三个
来源但不含正文，界面会提示"未连接本地服务"。

## 站内链接解析

归档下来的页面保留的是 palantir.com 上的原始 href，例如 `/docs/foundry/slate/concepts-events/`。
浏览器会把它拼到本机地址上，所以 `server.py` 在静态文件找不到时，会按 `data/index.json`
里的原始 URL 反查本地文件再返回。语言由 Referer 决定：从 `page_zh.html` 点出去拿中文版，
否则拿英文版，因为 href 本身不带语种。归档里没有的链接按来源页 302 到线上对应站点
（`content/docs/`、`content/website/` 去 www.palantir.com，`articles/` 去 blog.palantir.com），
不再返回 JSON 404。博客和官网的 slug 共用 `/` 根，因此两个 host 的映射分开存放，
按 Referer 决定先查哪一个。

Palantir 会重命名文档 URL（`/docs/foundry/workshop/widgets-object-table/` 变成
`/docs/foundry/workshop-widgets/object-table/`），改名前后两种写法在语料里同时存在。
`data/url_aliases.json` 记录旧路径到已归档页面的映射，由下面这个工具生成：

```bash
python3 tools/resolve_url_aliases.py                  # 解析语料里无法命中的链接
python3 tools/resolve_url_aliases.py --scan-archived  # 再反向探测已归档页面被线上移走的情况
```

`--scan-archived` 会对每个已归档文档 URL 发一次 HEAD（约 5400 次，几分钟），
因此只在怀疑发生批量改名时运行。

文档页的标题 id 存的是 `user-content-<slug>`，而页内链接指向 `#<slug>`，服务端在返回
`content/docs/` 下的 HTML 时会剥掉这个前缀，前端 iframe 里也做同样处理以兼容静态托管。

## 内容漂移

`tools/update_docs.py` 默认只复查 sitemap 里 `<lastmod>` 变过的页面。Palantir 有时改了
正文却不动 lastmod，manifest 里还有 1418 个条目的 lastmod 是空的，这些页面永远不会被
复查。需要彻底核对时加 `--check-all-etags`，它会对全部本地页面做 ETag 探测；第一轮只
记录 ETag，从第二轮起才能识别出变化。

## 分类体系

| 主分类 | 文章数 | 二级子分类 |
|--------|--------|-----------|
| 工程与技术 | 160 | 软件工程、信息安全、Foundry 架构、前端工程、生产基础设施、软件供应链等 |
| 产品 | 103 | Foundry、AIP、Apollo、Ontology、ERP 软件、机器学习、RFX 博客系列 |
| 公司 | 66 | 合作伙伴、国防、医疗、供应链 |
| 隐私与公民自由 | 63 | 隐私、公共政策、AI 伦理、负责任 AI、Palantir 解读、FAQ |
| Palantir 全球 | 53 | 英国、德国、法国、日本、西班牙语 |
| 企业文化 | 32 | 企业文化、实习、招聘、团队、角色 |

## 项目结构

| 文件 | 说明 |
|------|------|
| `app.py` | Streamlit 包装，嵌入已部署的 GitHub Pages 归档 |
| `index.html` | 归档页面（通过相对路径加载 `data/index.json` 和内容文件） |
| `server.py` | 本地服务，提供静态文件、`/api/status`、`/api/search`、`/api/update` |
| `search_index.py` | 构建与查询全文搜索索引（SQLite FTS5） |
| `tools/resolve_url_aliases.py` | 解析被上游改名的 URL，生成 `data/url_aliases.json` |
| `complete_docs.py` | 抓取文档正文；`extract_content` 合并页面上全部 markdownDoc 容器 |
| `requirements.txt` | Python 依赖 |
| `rebuild_full.py` | 重建 index.html 的脚本（从原始数据生成） |
| `classified_articles.json` | 按标签分类的文章数据 |
| `page_data.json` | 页面渲染数据 |

## 部署到 Streamlit Community Cloud（可选）

1. 将本仓库推送到 GitHub
2. 前往 [share.streamlit.io](https://share.streamlit.io)
3. 点击 **New app**，选择 `FuShanUA/PBA` 仓库
4. 主文件路径填 `app.py`
5. 点击 **Deploy**
