# Dify 自托管工具集

这是一套可复用的 Dify 自托管集成：

- 受限且带鉴权的 MinerU PDF 转 Markdown 包装服务
- 支持类型区分、只读访问的 `SKILL.md` Directory 服务
- 两个可直接安装的 Dify 原生工具插件
- 无法安装原生插件时可用的 Dify Custom Tool OpenAPI Schema

这是独立的社区项目，不包含公司名单、内部文档、服务器配置、密钥、模型权重或 MinerU 源码副本。

## 目录说明

| 路径 | 作用 |
| --- | --- |
| `services/mineru-adapter` | 校验 PDF、调用 MinerU、处理同步/异步任务、规范 Markdown，可选改写图片 URL |
| `services/skill-directory` | 安全扫描目录/ZIP、识别 Skill 类型、确定性检索并拼装上下文 |
| `plugins/mineru-adapter` | 接收 Dify 文件变量，返回 Markdown 文本、变量和 `.md` 文件 |
| `plugins/skill-directory` | 提供 context、list、open、search、read 五类原生工具 |
| `openapi` | 与 HTTP 服务对应的 Custom Tool Schema |
| `examples/skills` | 完全虚构的公开测试 Skill |

## 调用关系

```text
Dify 工作流
  ├─ MinerU 插件 ──> mineru-adapter ──> MinerU API/模型
  └─ Skill 插件  ──> skill-directory ──> 只读 SKILL.md 目录
```

默认 Compose 不映射宿主机端口。Dify 和两个服务通过现有 Docker 网络通信。

## 环境要求

- Docker Engine 和 Compose v2
- 已部署的 Dify，以及它使用的 Docker 网络
- 本地开发使用 Python 3.12
- CPU 版 MinerU 镜像、模型和工作数据建议至少预留 25 GiB 磁盘
- 默认 CPU 配置建议至少有 8 GiB 可用内存

默认 MinerU 配置一次只处理一个任务，优先保证普通服务器稳定。GPU、多实例调度和高并发队列不在默认配置范围内。

## 一、准备配置

```bash
cp .env.example .env
docker network ls --format '{{.Name}}'
openssl rand -hex 32
openssl rand -hex 32
```

编辑 `.env`：

- `DIFY_NETWORK`：填写 Dify 容器所在网络
- `MINERU_TOOL_API_KEY`：填写第一次生成的随机值
- `SKILL_DIRECTORY_API_KEY`：填写第二次生成的随机值
- `SKILLS_HOST_PATH`：填写 Skill 目录；默认使用公开示例

两个 Key 必须不同，且不要提交 `.env`。

## 二、构建并下载 MinerU 模型

```bash
docker compose build mineru-engine mineru-adapter skill-directory
```

把 MinerU pipeline 模型下载到命名卷：

```bash
docker compose run --rm --no-deps \
  -e MINERU_MODEL_SOURCE=modelscope \
  --entrypoint mineru-models-download \
  mineru-engine -s modelscope -m pipeline
```

需要使用 Hugging Face 时，把命令中的两个 `modelscope` 都改成 `huggingface`。下载和使用模型时仍需遵守 MinerU、模型和依赖项目各自的许可证。

启动：

```bash
docker compose up -d
docker compose ps
```

如果暂时只使用 Skill Directory：

```bash
docker compose up -d skill-directory
```

## 三、打包并安装 Dify 原生插件

按照 [Dify CLI 官方文档](https://docs.dify.ai/en/develop-plugin/getting-started/cli)安装当前 CLI，然后执行：

```bash
DIFY_PLUGIN_CLI=/path/to/dify ./scripts/package-plugins.sh
```

`dist/` 中会生成：

- `mineru-pdf-markdown-0.1.0.difypkg`
- `skill-directory-0.1.0.difypkg`
- `SHA256SUMS`

在 Dify 中：

1. 打开右上角 **插件**。
2. 选择 **安装插件 > 通过本地文件**。
3. 分别上传两个 `.difypkg`。
4. MinerU Provider 地址填写 `http://mineru-adapter:8080`，Key 填 `MINERU_TOOL_API_KEY`。
5. Skill Directory Provider 地址填写 `http://skill-directory:8080`，Key 填 `SKILL_DIRECTORY_API_KEY`。

MinerU 的 `pdf_to_markdown` 参数 `file` 可以直接绑定开始节点的文件变量，不需要把文件改成 URL。输出同时包含完整 Markdown、可选变量和可下载 `.md` 文件。

Skill 场景优先使用 `get_skill_context`：把完整用户问题传给 `query`，工具会一次完成 Skill 选择、引用检索和上下文拼装，然后把 `context` 交给一个普通 LLM 节点。它不会额外调用模型。

自托管 Dify 开启签名校验时，未签名的本地 `.difypkg` 可能被拒绝。先审查源码，再按 [Dify 本地插件说明](https://docs.dify.ai/en/develop-plugin/publishing/marketplace-listing/release-by-file)决定签名或是否调整由管理员控制的校验设置。

## 四、OpenAPI 备用方案

在 **工具 > 自定义工具** 中导入 Schema，并把鉴权配置为 Header `X-API-Key`：

- `openapi/dify-mineru-pdf-to-markdown.yaml`
- `openapi/dify-skill-directory-tool.yaml`
- `openapi/dify-skill-context-fast.yaml`

PDF 上传优先使用原生插件，因为它能直接读取 Dify 文件对象。OpenAPI 中的异步 submit/status/result 接口适合需要显式轮询的工作流。

## 五、Skill 类型

在 `SKILL.md` YAML front matter 中填写：

```yaml
---
name: my-skill
description: 这个 Skill 处理什么问题
version: 1.0.0
skill_type: knowledge
tags: [example]
---
```

- `knowledge`：读取证据并只根据内容回答
- `workflow`：返回流程说明；权限检查和实际动作由 Dify 工作流负责
- `hybrid`：根据信息查询或动作请求选择对应策略

Directory 服务永远不会执行 Skill 中的脚本。涉及受保护内容时，应先在 Dify 工作流中做用户权限检查，再调用 Skill 工具。

## 六、安全边界

- 不要给两个 HTTP 服务发布公网端口
- Skill 目录保持只读挂载
- 不要把 API Key 做成开始节点或 LLM 可见参数
- PDF、转换结果、提取图片和 Skill 内容都可能是敏感数据
- 开源前继续运行 `./scripts/check-secrets.sh`

详细说明见 [SECURITY.md](SECURITY.md)。本仓库原创代码使用 Apache-2.0；MinerU、模型、Dify 和其他依赖保留各自许可证，见 [NOTICE](NOTICE)。
