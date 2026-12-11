# Balatro 网页版 NAS 部署

在网页打开前读取 NAS 存档。游戏产生设置、解锁进度或当前跑局的存档时，页面会自动同步到 NAS 的 `balatro-save.json`。跑局进度按游戏自己的存档点恢复。打到存档点后等到 **NAS 已保存**，即可关闭浏览器、重建容器，或换设备打开同一 NAS 地址续玩。

## 用 Docker Compose 部署

将仓库里的 `compose.yaml` 和 `.env.example` 放到 NAS。Compose 默认拉取 `ghcr.io/panda-995/balatro-nas:latest`。如果要锁定某次构建，可从对应的 GitHub Actions 运行记录下载 `nas-compose`，其中的 Compose 使用镜像摘要。

把自己有权使用的 [上游网页项目](https://github.com/ns2250225/Balatro)放在 `upstream/`。默认从 `upstream/web/index.html` 加载游戏，已核对的上游提交是 `10fbbb4e9f049d09bf0e2338787cb34dbfff516c`。

在 NAS 的 SSH 终端进入 `compose.yaml` 所在目录。可以用下面的命令准备源码，也可以在另一台电脑上准备好 `upstream/` 后传到 NAS。

```sh
git clone https://github.com/ns2250225/Balatro.git upstream
git -C upstream checkout 10fbbb4e9f049d09bf0e2338787cb34dbfff516c
mkdir -p saves
cp .env.example .env
id
```

将 `.env` 的 `BALATRO_UID`、`BALATRO_GID` 设成有权写入存档目录的 NAS 用户和组的数字 ID。默认使用同一目录下的 `./saves`。如需指定其他共享文件夹，先创建目录并授予该用户写权限，再设置 `BALATRO_SAVES`，例如 `/volume1/docker/balatro/saves`。源码目录也可用 `BALATRO_SOURCE` 指定。

```sh
docker compose pull
docker compose up -d
docker compose ps
```

打开 `http://NAS的IP:8765`。端口可在 `.env` 里用 `BALATRO_PORT` 修改。此方案为可信局域网内的个人部署，所有访问者共用一份存档。切换设备前等到 **NAS 已保存**，同一时间只用一个页面玩。

## 自动构建和镜像发布

默认分支收到部署相关文件的更新后，GitHub Actions 会构建 `linux/amd64` 和 `linux/arm64` 镜像，并用仓库的 `GITHUB_TOKEN` 推送到 `ghcr.io/<账号>/<仓库>`。也可以在默认分支手动运行 **Publish NAS image**。镜像包含静态服务和存档同步代码，游戏网页资源在部署时通过只读目录挂载。

GHCR 包的可见性需要单独设置。要支持 NAS 匿名拉取，首次发布后在 GitHub Packages 的包设置中将镜像设为 **Public**。下载新构建的 `nas-compose` 后，用其中的 `compose.yaml` 替换 NAS 上的 Compose 文件，再运行 `docker compose pull` 和 `docker compose up -d`。

有 Dockerfile 的源码目录也可以在本机测试。完成上面的目录和 `.env` 配置后运行：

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
