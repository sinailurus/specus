# 第三方组件声明

Specus 捆绑并使用了以下第三方组件，在此致谢。

## cloudflared

- 来源：<https://github.com/cloudflare/cloudflared>
- 版本：随镜像构建锁定（见 Dockerfile 中的 `CLOUDFLARED_VERSION`）
- 许可协议：Apache License 2.0
- 用途：Cloudflare Tunnel 连接器（本镜像内嵌其二进制）
- 许可文本：<https://github.com/cloudflare/cloudflared/blob/master/LICENSE>

cloudflared 是 Cloudflare, Inc. 的产品。本项目是独立的第三方管理工具，
与 Cloudflare, Inc. 无隶属或背书关系。Cloudflare、Cloudflare Tunnel 及
相关标志为 Cloudflare, Inc. 的商标，本项目中对其的引用仅用于说明兼容性。

## Python 依赖

| 组件 | 许可协议 |
| --- | --- |
| FastAPI | MIT |
| Uvicorn | BSD-3-Clause |
| python-multipart | Apache-2.0 |
