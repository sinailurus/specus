# Specus

Specus（拉丁语「隧道、暗渠」，古罗马引水渠用词）是一个自部署的 Cloudflare Tunnel 图形管理器：在网页上管理隧道、连接器与路由，不必再手敲 cloudflared 命令行。

本项目在开发过程中使用了 AI 辅助。

> 本项目与 Cloudflare, Inc. 无隶属关系。Cloudflare、Cloudflare Tunnel 及相关标志为 Cloudflare, Inc. 的商标。

## 功能

- 隧道管理：列表、创建、删除（调用 Cloudflare API v4）
- 连接器：启动 / 停止 cloudflared、异常退出自动重启、开机自连
- 路由：公网域名 + 内网服务地址，自动匹配 DNS Zone 并写入 CNAME
- 日志：cloudflared 运行日志实时查看
- 数据备份：导出 / 导入 zip 备份包，导入前自动留档、一键回滚；默认不含凭据，可勾选包含（密文，仅本机密钥可解）
- 隐私政策与使用条款随应用内置（设置页可查看）

## 界面

| 隧道 | 路由 |
| --- | --- |
| ![隧道](docs/screenshots/ui-tunnels.png) | ![路由](docs/screenshots/ui-routes.png) |

截图中数据为假数据（演示模式生成），非真实配置。

## 快速开始（Docker Compose）

```bash
mkdir specus && cd specus
curl -O https://raw.githubusercontent.com/sinailurus/specus/main/docker-compose.yml
curl -O https://raw.githubusercontent.com/sinailurus/specus/main/.env.example
mv .env.example .env
# 编辑 .env，设置 AUTH_PASSWORD
docker compose up -d
```

浏览器访问 `http://NAS_IP:8320`。

### Windows 用户

Docker Desktop 的 host 网络指向虚拟机而非 Windows 本机，请使用 compose 文件中的 bridge 备选配置，回源地址填 `host.docker.internal:端口`。详见 docker-compose.yml 内注释。

## 配置

| 环境变量 | 说明 | 默认 |
| --- | --- | --- |
| `AUTH_PASSWORD` | 访问密码，留空则不启用登录 | 空 |
| `TZ` | 时区 | `Asia/Shanghai` |
| `DATA_DIR` | 数据目录 | `/data` |

数据（数据库、密钥、配置）全部保存在挂载的 `/data` 目录内，升级 = 拉新镜像重建容器，数据无损。

## 许可与声明

- 本项目代码：PolyForm Noncommercial License 1.0.0，见 [LICENSE](LICENSE)
- 镜像内嵌 cloudflared（Apache-2.0），声明见 [THIRD_PARTY.md](THIRD_PARTY.md)
- README 中的界面截图仅作演示用途，数据均为虚构
