# CINEMA HUB (`cinema-core`)

基于 Python 3.12 与 React 19 的一体化自托管影视索引、追更订阅与媒体库整理终端，以单容器统一覆盖电影、电视剧与动画片的发现、搜种、下载绑定及规范重命名迁移入库全链路。

## 核心特性
- **零内置可扩展索引引擎**：支持自由增删 `RSS`、`TORZNAB` 与声明式 `YAML`（HTML / JSON / XML）三类索引器，按电影 → 电视剧 → 动画片顺序排列并按频道精确路由检索，内置 Ani-RSS 风格的 Mikan 番剧页字幕组 RSS 自动发现，支持一键「▶ 全部测速」并发体检所有已启用站点。
- **分类发现、周期榜单与当季新番**：
  - 电影与剧集频道提供「分类筛选（含近期上映排序、纯电视剧过滤综艺、隐藏已入库开关）/ 排行榜（默认历史榜，冲突选项自动屏蔽隐藏）」；
  - 动画频道提供「分类筛选（默认走 TMDB 亚秒级引擎，支持类型、国家地区、题材标签、年份、新旧播出排序与隐藏已入库）/ 当季新番（Bangumi 按周一至周日分日展示，支持仅看未订阅过滤）/ 排行榜」，启动后后台预热首页目录缓存，各数据源海报全链路严格一致；
  - 卡片右上角采用全大写英文状态标自动标示上映、连载与入库状态（电影：`UPCOMING` / `THEATRICAL` / `RELEASED`；剧集与动画：`UPCOMING` / `AIRING` / `ENDED`，实时拉取 TMDB 剧集连载状态并本地缓存；已入库/已订阅标示 `IN LIB` / `SUBBED`），前端内置请求防抖、中断与内存缓存防超时。
- **全品类订阅、字幕组追更与 Emby / Jellyfin 媒体库同步**：
  - **资源弹窗快捷筛选与入库预览**：资源检索弹窗支持清晰度（`2160P` / `1080P`）与字幕/封装快捷过滤（电影：`中字` / `REMUX`；剧集与动画：`简中` / `繁中` / `仅合集`），并实时展示下载后的预计目标入库路径；
  - **电影订阅**：支持对已宣发上映但暂无高清资源的电影开启出源监控（严格校验有效做种活跃度，杜绝死种误触发），检索结果按种子活跃度从高到低排列并展示清晰度；命中资源自动推送下载并发送 NTFY 通知；
  - **剧集与动画订阅**：检索结果按字幕组分组去重并精准区分合集与单集，支持锁定指定字幕组追更、多季绝对集号（如 E29–E38）自动偏移对齐、我的订阅按片名或字幕组实时搜索，以及在订阅卡片一键「搜资源」补下缺集；
  - **Emby / Jellyfin API 自动联动**：库内剧集与 Bangumi 单季标号及已播集数精准对齐，区分「库内齐全」「追平进度」与真实漏集，支持手动一键同步及后台每 20 分钟定时自动同步进度。
- **多主流下载器、实时心跳告警与三合一统一迁移整理**：原生支持 **qBittorrent / Transmission / Aria2 / Deluge** 四类主流下载器（支持 Hash / 标签 / 保存目录三级追踪与移库后自动清理下载器残留任务）；后台定时探测下载器真实心跳并在顶栏实时反映离线态，整理失败或下载器连续失联时自动推送去重 NTFY 告警；下载完成后按 3 套命名模板（支持「选择变量」与一键「恢复默认」，自动沿用原文件扩展名）重命名迁移入库并自动配对迁移外挂字幕。
- **安全访问控制**：首次启动无默认密码建管向导、`scrypt` 密码哈希、`HttpOnly` 单管理员会话凭证与 NTFY 精简推送。

## 快速部署

```bash
docker run -d \
  --name cinema-hub \
  --restart unless-stopped \
  -p 11040:11040 \
  -e TZ=Asia/Shanghai \
  -v ./data:/data \
  -v /path/to/downloads:/DOWNLOADS \
  -v /path/to/library:/LIBRARY \
  hyperastra/cinema-core:latest
```

启动后访问 `http://<主机地址>:11040` 完成首个管理员账号初始化。

## 环境变量

| 变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `CM_HOST` | `0.0.0.0` | Web 控制台监听地址 |
| `CM_PORT` | `11040` | Web 控制台监听端口 |
| `CM_DATA_DIR` | `/data` | 数据库、缩略图缓存与配置目录 |
| `CM_DOWNLOADS_DIR` | `/DOWNLOADS` | 默认专用下载目录路径 |
| `CM_LIBRARY_DIR` | `/LIBRARY` | 默认媒体库根路径 |

---

## 索引器接入与声明式 YAML 规则语法

在 Web 控制台「04 索引管理 → + 添加索引器」中，可通过以下三种方式灵活接入任意外部资源站：

1. **RSS 订阅源 (`rss`)**：适用于一切提供搜索 RSS / Atom 的动漫或 BT 站点。在地址中使用 `{query}` 占位符传递搜索关键词即可（如 `https://example.org/rss?q={query}`）。
2. **TORZNAB 接口 (`torznab`)**：兼容标准 Torznab API（可直接对接 Jackett / Prowlarr 或支持 Torznab 的私站接口）。
3. **声明式 YAML 规则站 (`yaml`)**：适用于返回 HTML 页面、JSON API 或自定义 XML 的资源站，无需改动源码即可在界面直接新增、测试并保存。

### YAML 规则结构说明

```yaml
name: 站点显示名
base_url: https://example.org
mode: html                  # 支持 html | json | xml
encoding: utf-8             # 可选，默认 utf-8

search:
  path: /search             # 支持 {query} / {query_encoded} / {category} 占位符
  method: GET               # GET | POST
  content_type: form        # POST 时可选 form | json
  params:                   # GET 查询参数或 POST 表单参数
    q: "{query}"
    cat: "{category}"
  body: {}                  # POST JSON 请求体（设置后自动按 JSON 发送，同样支持占位符）
  headers: {}               # 可选自定义 HTTP 请求头
  category_map:             # 按电影/剧集/动画映射站点分类参数
    movie: "movies"
    tv: "tv"
    anime: "anime"

rows:
  selector: "table.list tbody tr"   # html / xml 行选择器（支持 CSS 或以 xpath: 开头的原生 XPath）
  json_path: "data.results"         # json 模式下的数据数组路径（点号分隔）

fields:
  title:
    selector: "td.name a"           # html/xml 用 selector，json 用 path
  download:
    selector: "a[href*='.torrent']"
    attribute: href                 # 提取 HTML 属性值（默认提取文本）
  magnet:
    selector: "a[href^='magnet:']"
    attribute: href
  infohash:
    path: "infohash"                # 若仅有 40 位 hex infohash 且无 magnet，引擎会自动拼接磁力链接
  details:
    selector: "td.name a"
    attribute: href
  size:
    selector: "td.size"             # 支持纯字节数或带单位字符串（如 1.45 GB）
  seeders:
    selector: "td.seeders"
  leechers:
    selector: "td.leechers"
  date:
    selector: "td.date"             # 支持 Unix 时间戳、ISO8601 或 RFC2822 日期
```

### 字段后处理过滤器 (`filters`)

任意 `fields.*` 节点均可附带 `regex`（正则捕获）与 `filters` 链式处理器：

```yaml
fields:
  magnet:
    path: "info_hash"
    filters:
      - name: trim
      - name: prepend
        args: "magnet:?xt=urn:btih:"
      - name: replace
        args: ["old", "new"]
      - name: re_replace
        args: ["\\s+", " "]
```

### JSON API 站点示例（GET / POST）

```yaml
# 示例：JSON GET 接口
name: Demo JSON API
base_url: https://api.example.org
mode: json
search:
  path: /v1/search
  method: GET
  params:
    q: "{query}"
rows:
  json_path: "data.results"
fields:
  title:
    path: "title"
  infohash:
    path: "infohash"
  size:
    path: "size_bytes"
  seeders:
    path: "seeders"
  leechers:
    path: "leechers"
  date:
    path: "created_at"
```
