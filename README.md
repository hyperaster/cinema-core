```text
SYS.MODULE // CINEMA-CORE
CLASS      :: SELF-HOSTED MEDIA INDEXER, SUBSCRIPTION TRACKER & ORGANIZER
RUNTIME    :: PYTHON 3.12 + SQLITE + REACT 19
```

# CINEMA-CORE

[![IMAGE](https://img.shields.io/badge/DOCKER_HUB-cinema--core-F3C704?style=flat-square&labelColor=191919)](https://hub.docker.com/r/hyperastra/cinema-core)
[![ARCH](https://img.shields.io/badge/PLATFORM-amd64_%7C_arm64-191919?style=flat-square&labelColor=35373C)](https://github.com/hyperaster/cinema-core/actions)
[![UI](https://img.shields.io/badge/WEBUI-Endfield_x_PRTS-00FFA2?style=flat-square&labelColor=191919)](#01--overview)

> 一体化自托管影视索引、追更订阅与媒体库自动整理终端（**CINEMA HUB**）。基于 Python 3.12 + SQLite 与 React 19 构建，以单容器统一覆盖电影、电视剧与动画片的发现、搜种、多下载器投递及规范重命名迁移入库全链路。

---

## 01 // OVERVIEW

- **Endfield × PRTS WebUI**：PC 与移动端自适应布局，默认跟随系统深浅主题与动态图标（炭灰深色 / 混凝土浅灰），统一工业黄 `#F3C704`，设置页采用短列优先双列排布并内置请求防抖、中断与内存缓存。
- **零内置可扩展索引引擎**：支持自由增删 `RSS`、`TORZNAB` 与声明式 `YAML`（HTML / JSON / XML）三类索引器，按电影、电视剧、动画片频道精确路由检索；内置 Mikan 番剧页字幕组 RSS 自动发现、一键「全部测速」、公共 Tracker 自动注入与 BEP-15 UDP 实时测活、TMDB 英文名补充检索及 YTS 多清晰度展开。
- **四页签频道与当季新番**：电影、剧集、动画频道统一提供「分类发现 → 我的库存 → 我的订阅 → 正在下载」四页签流程；动画频道集成 Bangumi 当季新番分日展示、周期榜单与未订阅过滤；卡片右上角自动标示上映、连载与入库状态徽标（`UPCOMING` / `THEATRICAL` / `RELEASED` / `AIRING` / `ENDED` / `IN LIB` / `SUBBED`）。
- **全品类订阅与媒体库联动**：资源弹窗支持清晰度与字幕/封装快捷过滤并实时预览预计入库路径；支持电影出源监控（严格校验有效做种活跃度）、剧集与动画按字幕组锁定追更及多季绝对集号自动偏移；支持 Emby / Jellyfin 动态库绑定、缺集判定、手动一键同步与后台定时同步进度。
- **四类下载器与自动整理入库**：原生支持 **qBittorrent (v5.3+) / Transmission / Aria2 / Deluge** 四类下载器，支持可配置三频道下载器标签（`qb_tag_movie` / `qb_tag_tv` / `qb_tag_anime`）、做种模式（硬链 / 跨卷复制）与独立「入库删下载任务 / 入库删下载记录」开关；支持 `.torrent` 失败重试、磁力回退、一键重推与补 Tracker；下载完成后按 3 套命名模板重命名迁移入库并自动配对迁移外挂字幕。
- **安全访问控制与告警**：首次启动无默认密码建管向导，内置 `scrypt` 密码哈希、`HttpOnly` 会话凭证、下载器实时心跳探测与 NTFY 主备回退告警推送。

---

## 02 // DEPLOYMENT

```yaml
services:
  cinema-hub:
    image: hyperastra/cinema-core:latest
    container_name: cinema-hub
    restart: unless-stopped
    ports:
      - "11040:11040"
    environment:
      - TZ=Asia/Shanghai
      - CM_PORT=11040
      - CM_DATA_DIR=/data
      - CM_DOWNLOADS_DIR=/DOWNLOADS
      - CM_LIBRARY_DIR=/LIBRARY
    volumes:
      - ./data:/data
      - ./downloads:/DOWNLOADS
      - ./library:/LIBRARY
```

### 环境变量

| 变量 | 默认 | 说明 |
| :--- | :--- | :--- |
| `CM_HOST` | `0.0.0.0` | Web 控制台监听地址 |
| `CM_PORT` | `11040` | Web 控制台监听端口 |
| `CM_DATA_DIR` | `/data` | 数据库、缩略图缓存与配置目录 |
| `CM_DOWNLOADS_DIR` | `/DOWNLOADS` | 默认专用下载目录路径 |
| `CM_LIBRARY_DIR` | `/LIBRARY` | 默认媒体库根路径 |

启动后访问 `http://<host>:11040`，首次打开按初始化向导创建首个管理员账号即可开始配置索引器、下载器与媒体库路径。

---

## 03 // INDEXER & YAML SPEC

在 Web 控制台「索引管理 → + 添加索引器」中，可通过以下三种方式接入任意外部资源站：

1. **RSS 订阅源 (`rss`)**：适用于一切提供搜索 RSS / Atom 的动漫或 BT 站点。在地址中使用 `{query}` 占位符传递搜索关键词即可（如 `https://example.org/rss?q={query}`）。
2. **TORZNAB 接口 (`torznab`)**：兼容标准 Torznab API（可直接对接 Jackett / Prowlarr 或支持 Torznab 的私站接口）。
3. **声明式 YAML 规则站 (`yaml`)**：适用于返回 HTML 页面、JSON API 或自定义 XML 的资源站，无需改动源码即可在界面直接新增、测试并保存。

### 3.1 YAML 规则结构说明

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

### 3.2 字段后处理过滤器 (`filters`)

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

### 3.3 JSON API 站点示例（GET / POST）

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
