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

顶部搜索框对博客、官网、文档、专利、合同、视频六个来源做全文检索。检索由本地服务提供：`server.py`
暴露 `GET /api/search`，背后是 `data/search.sqlite` 里的 SQLite FTS5 索引，覆盖每个
页面的中英文两个版本，当前 21362 条记录、120MB。

索引文件不入 git，需要在本地生成：

```bash
python3 search_index.py build --full   # 首次全量构建，约两分钟
python3 search_index.py build          # 增量，只重新解析改动过的页面
python3 search_index.py stats          # 查看索引状态
```

点"更新"跑完抓取后会自动做一次增量重建，日常不需要手动维护。

### 关键词与语义两种检索

搜索栏左侧有「关键词 / 语义」切换。关键词走上面的 FTS5 索引，只匹配字面
token，搜「医院怎么排班」命中 0 条。语义检索把查询和每条视频的中英文标题、
简介、字幕采样一起向量化，按余弦相似度排序，同一个查询能返回 43 条，排在
前面的正是 HCA 的排班案例。语义检索目前只覆盖视频栏目，向量存在
`data/semantic.sqlite`，由下面的命令生成：

```bash
python3 tools/build_video_embeddings.py   # 增量，只重算内容变过的视频
```

向量文本包含字幕采样，所以视频中段才出现的话题也能被搜到。嵌入用的是
DashScope `text-embedding-v4`（1024 维），密钥与翻译共用。

全量重建先写 `data/search.sqlite.build`，提交并 checkpoint 之后才原子替换到
`data/search.sqlite`，因此中途 Ctrl-C 或断电都不会破坏已有索引，服务也不会读到
写了一半的数据库。

中文没有分词，索引把每个汉字切成独立 token，查询时按短语匹配，因此"数据血缘"这类
两三个字的词也能命中正文。结果按来源分面（全部 / 博客 / 官网 / 文档），命中片段里
高亮关键词，点击结果在弹窗中打开对应的本地页面。文档源浏览时工具栏只保留搜索框，
输入关键词即切换到跨来源的结果列表，清空后回到文档浏览器。

部署到 GitHub Pages 时没有后端，搜索自动退回内存中的标题与摘要匹配，仍覆盖全部
来源但不含正文，界面会提示"未连接本地服务"。

## 视频栏目

视频栏目收录 Palantir 相关的播客、访谈和演讲视频，数据来自本机
`~/Podcast and Speech` 目录。扫描时以字幕文件为准：目录里只要有 `.srt`
或 `.ass` 就算一条视频记录，视频文件本身可以不存在。视频 ID 从目录名、
字幕文件名或 `.info.json` 里提取；YouTube 视频用 oEmbed 补全标题、频道和
封面，X 视频从 `workflow.log` 里恢复推文链接，再用 fxtwitter 补全标题、
日期、封面和播放直链。目录分四类，同一个视频可以同时出现在多个
分类和子分类下：

- 官方系列：三级目录，第二级是 AIPCon、DevCon、FoundryCon、People of Palantir、
  Palantir Developers、Powered by Palantir、Palantir Offerings、Platforms、
  Investor Relations 等，第三级是各期会议（AIPCon 1-12、DevCon 1-7、
  FoundryCon LDN 2022 / US 2022 / US 2023 等）
- 人物：Alex Karp、Shyam Sankar、Trae Stephens、Joe Lonsdale、Louis Mosley、
  Bob McGrew、Peter Thiel、Gilman Louie、Chad Wahlquist、Chad Colton、
  Akshay Krishnaswamy、Ted Mabrey；Palmer Luckey、马斯克等暂不纳入
- 主题：Ontology、FDE、Foundry、Gotham、Apollo
- 行业：医疗、金融、制造、能源、国防、政府、汽车、航空航天、零售、电信

Data Management 与 Palantir 无关，已整体移出。

```bash
python3 tools/build_videos.py --enrich --fetch-dates
```

脚本按 YouTube 视频 ID 去重，把结果写入 `data/videos.json`。`--enrich` 用
YouTube oEmbed 补全标题、频道和缩略图，`--fetch-dates` 从视频页补全播出时间，
两者都写入 `data/videos_*_cache.json` 缓存。每条记录带 `bc`/`sc` 分类、`kind`
（播客 / 访谈 / 演讲 / 其他）和 `d`（播出日期）。视频栏目顶部可按类型筛选，
工具栏可按年份、月份筛选，并支持最新/最早排序；点击卡片在弹窗中打开
`content/video/page.html`，详情页内嵌 YouTube 播放器并保留原始链接。

分类树由 `tools/recategorize_videos.py` 重建：官方系列写入 `sc3` 三级结构，
主题按标题关键词匹配，人物按文件夹路径加标题人名匹配，行业则读取
`tools/classify_video_industries.py` 的结果。行业分类不看关键词，而是把字幕
正文按时间均匀采样后交给模型判断，只有某个行业在内容里占实质比重（约一成
以上篇幅）才会打上标签，顺带提到一次不算；结果缓存在
`data/video_industries.json`。人工修正写在 `data/video_category_overrides.json`，
优先级高于自动分类。AIPCon 2、7、9 三期原本缺失，已用
`tools/add_playlist_videos.py` 从官方播放列表补齐。

有些目录的文件名里根本没有视频 ID（例如 `FDE/Bob McGrew FDE Playbook` 只有
字幕），扫描器会静默跳过。`tools/resolve_video_ids.py` 用字幕文件名里的完整
标题去 YouTube 反查 ID，写入 `data/video_id_resolutions.json` 并带上置信度；
`tools/apply_resolved_ids.py` 再把置信度达标、且落在归档范围内的条目并入
`data/videos.json`。来自 X（Twitter）的条目 `platform` 标为 `x`，详情页给出
原帖链接而不是 YouTube 播放器。

左侧菜单里官方系列的第二级按「会议 → 产品 → 其他」分组显示，分组配置写在
`index.html` 的 `VIDEO_SERIES_GROUPS`：会议组 AIPCon、DevCon 置顶，其余按字母
排序，产品组和其他组内部一律按字母排序。会议下的各期（`sc3` 第三级）按该期
最早播出时间倒排，鼠标悬停显示日期区间，默认折叠，点击系列名左侧的箭头展开，
点击系列名本身仍是筛选。

标题和简介的中文翻译由 `tools/translate_videos.py` 生成，结果写入
`data/video_translations.json` 缓存，并回填到 `data/videos.json` 的 `tt`
（中文标题）和 `ds_zh`（中文简介）字段。卡片在中文界面显示 `tt`，详情页
先显示中文简介，英文原文折叠在下方；切换到英文界面时顺序相反。

## 合同与专利栏目

合同栏目（`data/contracts.json`）汇总五个来源：X 账号 @PLTRs_Palantir 的合同帖、
USAspending.gov 的联邦奖项、Palantir 投资者关系新闻稿、美国国防部合同公告和 SEC
EDGAR 文件中的合同段落。专利栏目（`data/patents.json`）收录 Google Patents 上
Palantir Technologies 的美国公开专利，含标题、摘要、CPC 分类、发明人和全文
（`content/patent/fulltext/`）。

两个栏目都由"更新"按钮增量维护，勾选对应来源后点击"开始更新"即可：

- 专利：按公开日期查询 Google Patents 上晚于本地最新记录的新公开，下载专利页面，
  用 DashScope 分类到既有分类体系并翻译标题，摘要与通俗解释由
  `translate_patent_abstracts.py` 增量补全；“可能关联的软件与应用场景”由
  `add_patent_applications.py` 生成（支持 `--shard/--shards` 分片并行），
  再经 `merge_patent_applications.py` 合并进 `data/patent_abstracts.json`。
- 合同：X 搜索需要登录态，cookie 默认读取
  `/Users/shanfu/Documents/ChatGPT/Tech Fix/palantir_contracts/cookies.json`
  （可用环境变量 `X_COOKIES` 覆盖）；cookie 失效时该来源自动跳过，其余四个公开
  来源照常更新。新帖用 DashScope 判断新签/续约/相关并提取客户与金额，英文内容
  翻译为中文后与既有记录合并，再由 `enrich_contracts.py` 统一补国家、市场、产品
  和金额标签。

每次写入前会把原文件备份为 `data/<name>.json.bak`。三个栏目的更新时间记录在
`data/section_status.json`，更新面板里显示为各栏目的"上次更新"。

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
| `tools/build_videos.py` | 从本地播客/访谈视频库生成 `data/videos.json`（可用 `--enrich` 补全 YouTube 元数据） |
| `tools/update_patents.py` | 从 Google Patents 增量抓取新公开专利，更新 `data/patents.json` |
| `add_patent_applications.py` | 为专利生成“可能关联的软件与应用场景”说明，分片写入 `data/patent_applications_shard*.json` |
| `merge_patent_applications.py` | 合并分片结果到 `data/patent_abstracts.json`（写入前自动备份） |
| `tools/update_contracts.py` | 增量合并 X、USAspending、IR、DoD、SEC 的合同记录 |
| `tools/fetch_x_contracts.mjs` | X 合同帖增量搜索（需要登录 cookie） |
| `complete_docs.py` | 抓取文档正文；`extract_content` 合并页面上全部 markdownDoc 容器 |
| `requirements.txt` | Python 依赖 |
| `rebuild_full.py` | 重建 index.html 的脚本（从原始数据生成） |
| `classified_articles.json` | 按标签分类的文章数据 |
| `page_data.json` | 页面渲染数据 |
| `data/videos.json` | 视频栏目数据（播客、访谈、演讲等），由 `tools/build_videos.py` 生成 |

## 部署到 Streamlit Community Cloud（可选）

1. 将本仓库推送到 GitHub
2. 前往 [share.streamlit.io](https://share.streamlit.io)
3. 点击 **New app**，选择 `FuShanUA/PBA` 仓库
4. 主文件路径填 `app.py`
5. 点击 **Deploy**
