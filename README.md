# CINEMA HUB (`cinema-core`)

基于 Python 3.12 与 React 19 的一体化自托管影视索引、追更订阅与媒体库整理终端，以单容器统一覆盖电影、电视剧与动画片的发现、搜种、下载绑定及规范重命名迁移入库全链路。

## 核心特性
- **零内置可扩展索引引擎**：支持自由增删 `RSS`、`TORZNAB` 与声明式 `YAML`（HTML / JSON / XML）三类索引器，每个站点独立标记适用分类（电影 / 电视剧 / 动画片），按电影 → 电视剧 → 动画片顺序清晰排列并按频道精确路由检索。
- **分类发现、周期榜单与当季新番**：
  - 电影与剧集频道提供「分类筛选 / 排行榜（本周·本月·本年·历史）/ 近期上映」；
  - 动画频道提供「分类筛选 / 当季新番（按放送日筛选并自动补全官方海报）/ 排行榜（本周·本月·本年·历史）」。
- **剧集与动画追更及停更监控**：支持专属 RSS 或频道索引器自动轮询追更、字幕组与关键词过滤、集数偏移、疑似停更天数检测以及完结作品一键整季下载整理。
- **三合一统一整理引擎**：统一下载至专用下载目录，校验完成后按 3 套简化命名模板（电影与动画剧场版共用、电视剧与动画番剧共用、动画 OVA 独立设置）重命名并迁移入库，自动配对迁移外挂字幕并清理空目录。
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
