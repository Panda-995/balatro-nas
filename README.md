# Balatro 网页版 NAS 部署

在网页打开前读取 NAS 存档。游戏产生设置、解锁进度或当前跑局的存档时，页面会自动同步到 NAS 的 `balatro-save.json`。跑局进度按游戏自己的存档点恢复。打到存档点后等到 **NAS 已保存**，即可关闭浏览器、重建容器，或换设备打开同一 NAS 地址续玩。

## 用 Docker Compose 部署

将 `compose.yaml` 放到 NAS，在容器管理器中用它创建项目，或在该文件所在目录运行：

```sh
docker compose up -d
```

默认创建 `./upstream` 和 `./saves`。首次启动时从 [上游网页项目](https://github.com/ns2250225/Balatro)下载固定提交 `10fbbb4e9f049d09bf0e2338787cb34dbfff516c`，只解压所需的 `web/`。随后打开 `http://NAS的IP:8765`。已有可用的网页文件会直接加载。

从旧版升级时，在原项目目录替换 `compose.yaml`，保留 `.env` 和原有目录，再运行同一条命令。自定义 `BALATRO_SAVES`、`BALATRO_SOURCE`、`BALATRO_PORT` 和 `BALATRO_UID`／`BALATRO_GID` 会继续生效。新建的空目录由容器准备权限，已有文件的权限沿用原设置。

此方案为可信局域网内的个人部署，所有访问者共用一份存档。切换设备前等到 **NAS 已保存**，同一时间只用一个页面玩。

## 容器重启或网页打不开

首次下载时网页会显示准备进度。下载失败可通过 `docker compose logs balatro` 查看原因。若 NAS 无法访问 `codeload.github.com`，也可把上游文件解压到 `upstream/Balatro-main/web/`，或在 `.env` 设置 `BALATRO_SOURCE` 指向 NAS 上已有的项目或 `web/` 目录。完全使用手动提供的文件时，可设置 `BALATRO_AUTO_INSTALL=0`。

```sh
docker compose ps
docker compose port balatro 8080
```

## 自动构建和镜像发布

默认分支收到部署相关文件的更新后，GitHub Actions 会构建 `linux/amd64` 和 `linux/arm64` 镜像，并用仓库的 `GITHUB_TOKEN` 推送到 `ghcr.io/<账号>/<仓库>`。也可以在默认分支手动运行 **Publish NAS image**。镜像包含静态服务和存档同步代码，游戏网页在 NAS 首次部署时下载到挂载目录。

这个 GHCR 包已公开，NAS 可匿名拉取。使用默认的 `latest` 标签时，运行 `docker compose up -d` 即可更新。也可从 Actions 下载 `nas-compose`，使用锁定某次构建的 Compose。

有 Dockerfile 的源码目录也可以在本机测试：

```sh
docker build -t balatro-nas:local .
BALATRO_IMAGE=balatro-nas:local docker compose up -d --pull never
```

## 迁移和验证存档

1. 有旧进度时，先在旧网页点工具栏 **⬇** 导出 JSON，再在 NAS 网页点 **⬆** 导入。
2. 开一局并打到游戏产生存档，或在游戏内改一项设置。看到 **NAS 已保存**，确认映射目录出现 `balatro-save.json`。
3. 用 `docker compose up -d --force-recreate` 重建容器，再用无痕窗口打开游戏核对进度。

如 NAS 暂时断开，已打开的页面会重试。浏览器允许本地存储且空间足够时，未确认的进度也会保留在当前浏览器，重新打开同一地址后继续同步。若另一页面已经更新 NAS，当前页面会提示先导出再载入 NAS 存档，避免旧页面覆盖新进度。

备份 NAS 上的 `balatro-save.json` 即可。恢复文件备份时，先关闭游戏页面并停止服务，再把备份放回该目录，然后用 `docker compose up -d` 启动。
