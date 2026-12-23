# CINEMA HUB (`cinema-core`)

基于 Python 3.12 与 React 19 的一体化自托管影视索引、追更订阅与媒体库整理终端，以单容器统一覆盖电影、电视剧与动画片的发现、搜种、下载绑定及规范重命名入库全链路。

## 核心特性
- **零内置可扩展索引引擎**：支持自由增删 `RSS`、`TORZNAB` 与声明式 `YAML`（HTML / JSON / XML）三类索引器，每个站点独立标记适用分类（电影 / 电视剧 / 动画片）并按频道精确路由检索。
- **分类发现与榜单**：电影与剧集接入 TMDB v3 多维筛选与榜单；动画片整合 BANGUMI 分类榜单与当季新番放送表，后端内置海报 WebP 本地磁盘缓存。
- **剧集与动画追更及停更监控**：支持专属 RSS 或频道索引器自动轮询追更、字幕组与关键词过滤、集数偏移、疑似停更天数检测、完结整季搜种下载以及 ANI-RSS 订阅 JSON 一键导入。
- **三合一统一整理引擎**：电影、电视剧、动画片共用一套绑定元数据整理引擎，支持硬链接 / 移动 / 复制入库、5 套独立路径命名模板（电影、电视剧、动画 TV、动画剧场版、动画 OVA）及外挂字幕自动配对重命名。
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
| `CM_DOWNLOADS_DIR` | `/DOWNLOADS` | 默认下载目录路径 |
| `CM_LIBRARY_DIR` | `/LIBRARY` | 默认媒体库根路径 |
