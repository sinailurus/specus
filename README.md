# Specus

Manage Cloudflare Tunnels from a web UI. Routes, DNS records, multi-account, live logs.
![Specus](docs/banner-1280x640.png)

Specus（拉丁语「隧道、暗渠」，古罗马引水渠用词）是一个自部署的 Cloudflare Tunnel 图形管理器：在网页上管理隧道、连接器与路由，不必再手敲 cloudflared 命令行。

本项目在开发过程中使用了 AI 辅助。

> 本项目与 Cloudflare, Inc. 无隶属关系。Cloudflare、Cloudflare Tunnel 及相关标志为 Cloudflare, Inc. 的商标。

## 功能

- 隧道管理：列表、创建、删除（调用 Cloudflare API v4）
- 连接器：启动 / 停止 cloudflared、异常退出自动重启（指数退避）、开机自连、运行中变更自动热重启
- 路由：公网域名 + 内网服务地址，自动匹配 DNS Zone 并写入 CNAME；支持备注、暂停 / 恢复（DNS 与配置保留）、忽略上游自签证书校验；改动公网域名会同步更新解析记录
- 日志：cloudflared 运行日志实时查看，支持一键复制与导出
- 凭据：API Token 加密落库、掩码展示，内置双语配置教程
- 数据备份：导出 / 导入 zip 备份包，导入前自动留档、一键回滚；默认不含凭据，可勾选包含（密文，仅本机密钥可解）
- 外观：自定义主题色、背景图预设与自定义背景
- 界面：适配 PC / 平板 / 手机，全部控件随主题渲染，浅色 / 深色自适应
- 安全：登录限速、会话签名、安全响应头等基础防护随版本内置
- 隐私政策与使用条款随应用内置（设置页可查看）

## 界面

| 隧道 | 路由 |
| --- | --- |
| ![隧道](docs/screenshots/ui-tunnels.png) | ![路由](docs/screenshots/ui-routes.png) |
| **凭据** | **设置** |
| ![凭据](docs/screenshots/ui-credentials.png) | ![设置](docs/screenshots/ui-settings.png) |

截图中数据为虚构演示数据，非真实配置。

## 快速开始

### 桌面版（Windows / macOS，免装 Docker）

1. 从 [Releases](https://github.com/sinailurus/specus/releases/latest) 按平台下载 zip 并解压
   - Windows：`Specus-*-windows-x64.zip`，双击 `Specus.exe`
   - macOS：M 系列芯片选 `apple-silicon`，Intel 芯片选 `intel`，双击 `Specus`（首次打开需在「系统设置 → 隐私与安全性」放行）
2. 浏览器自动打开 `http://127.0.0.1:8320`
3. 官方 cloudflared 连接器已内置在包内，无需单独安装
4. 详细步骤见压缩包内「使用说明.txt」（Windows）或「使用说明-Mac.txt」（macOS）

### NAS / 服务器（Docker Compose）

镜像发布在 Docker Hub（`sinailurus/specus`），同步推送 GHCR。

```bash
mkdir specus && cd specus
curl -O https://raw.githubusercontent.com/sinailurus/specus/main/docker-compose.yml
curl -O https://raw.githubusercontent.com/sinailurus/specus/main/.env.example
mv .env.example .env
# 编辑 .env，设置 AUTH_PASSWORD
docker compose up -d
```

浏览器访问 `http://NAS_IP:8320`。

#### Windows 用户

Docker Desktop 的 host 网络指向虚拟机而非 Windows 本机，请使用 compose 文件中的 bridge 备选配置，回源地址填 `host.docker.internal:端口`。详见 docker-compose.yml 内注释。

### 手机访问

与电脑在同一局域网时，直接访问 `http://NAS_IP:8320`，界面按屏幕宽度自适应。

## 配置

| 环境变量 | 说明 | 默认 |
| --- | --- | --- |
| `AUTH_PASSWORD` | 访问密码，留空则不启用登录 | 空 |
| `TZ` | 时区 | `Asia/Shanghai` |
| `DATA_DIR` | 数据目录 | `/data` |

数据（数据库、密钥、配置）全部保存在挂载的 `/data` 目录内，升级 = 拉新镜像重建容器，数据无损。

桌面版数据保存在 exe（或 Specus）旁的 `data` 文件夹，可经 `specus.ini` 改路径。

## 忘记密码怎么办

面板密码不做网页找回。按部署方式选择对应的重置方法，操作全程只在本机进行；恢复登录后建议立即重新设置强密码。重置只影响登录密码，隧道、路由与凭据数据全部保留。

### Docker Compose 部署

1. 打开 docker-compose.yml，在 specus 服务的 environment 中新增一行：

   ```yaml
   AUTH_PASSWORD_RESET: "1"
   ```

2. 重新启动容器：`docker compose up -d`
3. 用初始密码（`.env` 中的 `AUTH_PASSWORD`，未设置则直接进入面板）登录
4. 登录成功后，把 `AUTH_PASSWORD_RESET` 这行删掉并再次重启容器
5. 在「设置 → 登录密码」重新设置密码

### 绿联 UGOS Pro Docker 部署

按容器创建方式二选一，全程网页操作，无需 SSH。

方式 A：通过「项目」（Compose）创建的容器

1. 打开 Docker 应用 → 项目，找到 specus 项目 → 编辑 Compose 配置
2. 在 specus 服务的 environment 中新增一行：`- AUTH_PASSWORD_RESET=1`
3. 点击重新部署（容器自动重建，数据不受影响）
4. 用初始密码登录面板，重新设置密码
5. 再次编辑 Compose 配置，删除该行并重新部署

方式 B：手动创建的容器

1. 打开 Docker 应用 → 容器，停止 specus 后点右侧「···」→ 编辑
2. 在环境变量中新增：名称 `AUTH_PASSWORD_RESET`，值 `1`，保存并启动
3. 用初始密码登录面板，重新设置密码
4. 再次编辑，删除该环境变量并重启

### 桌面版（Windows / macOS）

1. 用记事本（macOS 用文本编辑）打开 Specus 旁边的 `specus.ini`
2. 在末尾新增一行：`reset_password = 1`
3. 保存后重新启动 Specus，用初始密码（ini 中的 `password` 字段）登录
4. 登录成功后，删掉 `reset_password` 这一行并再次重启，然后在「设置 → 登录密码」重新设置密码

如果连初始密码也丢失：删除 `specus.ini` 后重启会重新生成默认配置（密码停用）；数据都在 `data` 文件夹，不受影响。

## 安全建议

- 面板经隧道暴露公网前，务必在 `.env`（或 `specus.ini`）设置 12 位以上随机 `AUTH_PASSWORD`
- 更进一步可在 Cloudflare 侧为面板域名叠加 Access 策略，限制只有指定邮箱能访问
- 面板内修改的密码以哈希保存在本机数据目录；备份包不包含面板密码，恢复部署后密码回退为初始值，请重新设置

## 许可与声明

- 本项目代码：PolyForm Noncommercial License 1.0.0，见 [LICENSE](LICENSE)
- 镜像与桌面包内嵌 cloudflared（Apache-2.0），声明见 [THIRD_PARTY.md](THIRD_PARTY.md)
- README 中的界面截图仅作演示用途，数据均为虚构
