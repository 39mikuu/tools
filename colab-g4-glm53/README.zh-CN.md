# 中文部署说明

> 当前为待验证的安全迁移分支，尚未进行真实 Colab G4 / Cloudflare 联调。请勿直接用于生产或传输重要代码。

## 一次性 Cloudflare 配置

在 Zero Trust 创建专用的命名 Tunnel，把独立域名（例如 glm.example.com）的 HTTP origin 指向 **http://127.0.0.1:8091**。不要指向 Maya 的 8090 端口，也不要使用 Quick Tunnel。建议为整个域名设置 Cloudflare Access 的 Service Auth 策略，并启用 Protect with Access；禁用缓存，按需配置限流。Tunnel token 与 API key 是完全不同的凭据。

将 Tunnel token 写入本机仅当前用户可读的文件（chmod 600）；不要提交 Git。若启用 Access，分别准备 client ID 和 client secret 文件。

## 启动

使用 Linux、macOS 或 WSL，安装并登录官方 google-colab-cli。先确认 Colab 使用条款及账户权益允许该用途。模型 commit 请到 Hugging Face 的 Files and versions 查看并核对完整 40 位 SHA；不接受 main 等可变引用。

    ./start.sh 2.51 --session glm53-test --ctx 131072 \
      --hostname glm.example.com \
      --model-revision YOUR_40_HEX_MODEL_COMMIT \
      --token-file "$HOME/.config/cf/glm-tunnel.token"

启用 Access 时另加 --access-id-file 与 --access-secret-file。支持 2.51、3.05、4.05 bpw；目前没有重新验证性能。缺少编译工具时会停止；Python 依赖缺失时可提供审核后的完整带哈希 wheel 锁文件 --requirements-lock。没有锁文件时依赖 Colab 基础镜像，不能称为完全可复现。

启动成功后会显示 OpenAI / Anthropic HTTPS 地址以及随机 API key 的本机文件路径。客户端必须使用 Bearer 或 x-api-key；启用 Access 时还须提供 CF-Access-Client-Id 和 CF-Access-Client-Secret 两个请求头。不要把任何真实第三方供应商 API key 发给此服务。

## 停止

    ./stop.sh --session glm53-test

必须检查会话列表和 CU 消耗。隧道断开不代表停止计费。启动失败会尝试停止本次创建的实例；分配中断或停止失败需人工核对。不要复用有其他任务、挂载 Google Drive 或 GCP 凭据的 VM。

## 安全边界

不再使用 SSH；通过 Colab CLI 的 exec/upload 初始化。Maya 与边缘网关分别以非 root 用户运行，API key 与内部 Maya key 独立，管理接口不经过网关。Cloudflare 在边缘终止 HTTPS，并非端到端加密至 Maya。上游源码、模型格式解析器、Colab 镜像及 Cloudflare 配置仍需信任；对模型权重逐文件校验、依赖完整锁定、GPU 实测、SSE 与客户端实测尚未完成。参见英文 README。
