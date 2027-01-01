# 元析API

用一台电脑为同一局域网的手机、平板和其他电脑提供兼容 OpenAI 客户端的模型接口。程序会转发模型列表、普通对话、流式对话和文本向量请求；它不在本机运行模型。关闭主窗口时服务也会停止。

## 启动

- **Windows 发布版**：解压整个 `YuanxiAPI` 文件夹，双击 `元析API.exe`，不要单独移动程序文件。
- **Windows 源码版**：安装含 Tcl/Tk 的 Python 3.12，在项目目录双击 `run.bat`。脚本会在需要时创建 `.venv`，仅在依赖导入失败时联网安装。启动失败时窗口会暂停，请记下失败步骤和退出码。
- **Linux / macOS 开发环境**：使用带 Tk 的 Python 3.12。在项目目录执行以下命令；已有环境和依赖时只运行最后一行。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m yuanxi_api
```

### Windows 手动启动

如果双击无法启动，在项目根目录打开命令提示符（`cmd.exe`），逐行执行以下命令。已有环境和依赖时只需执行最后一行，终端会保留报错信息。

```bat
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m yuanxi_api
```

如果第一行找不到 Python 3.12，可改用 `py -3 -m venv .venv` 或 `python -m venv .venv`。若创建环境失败，请检查 Python 安装和项目目录的写入权限。

## 选择上游

1. **免费内置网关**：不需要填地址和密钥。点击「拉取模型」，列表只显示免费模型。搜索名称并单击一项，设为默认模型。
2. **自定义上游**：点击「＋ 添加」，输入名称、兼容接口的基础地址（例如 `https://example.com/v1`）和上游密钥。只填域名时会自动补上 `/v1`；也可粘贴以 `/models` 或 `/chat/completions` 结尾的完整地址。用下拉框切换配置，直接编辑即可自动保存，删除前需要确认。切换来源后请重新选择模型。
3. 点击「测试连通性」查看当前模式、耗时和模型数；选好默认模型后可用「测试对话」检查短回复。测试和实际调用都会将相应内容发送给所选上游，自定义上游可能收费。

## 连接局域网客户端

1. 选择端口（默认 `8888`），点击「启动服务」。服务监听 `0.0.0.0` 的所有 IPv4 网卡。Windows 防火墙首次询问时，仅在可信的专用网络中允许访问。
2. 把界面中与客户端同网段的**局域网访问地址**复制到客户端的基础地址栏，例如 `http://192.168.1.20:8888/v1`。本机可用 `http://127.0.0.1:8888/v1`。其他设备不能用 `127.0.0.1` 代替服务电脑的地址。
3. 复制**本地 API 密钥**到客户端，不要把上游密钥交给其他设备。模型可填实际 ID；对话中省略模型、传空字符串或填 `auto` 时使用当前默认模型。向量请求也适用此规则，建议明确填写支持向量的模型 ID。

运行时切换模式、配置或模型会影响新的请求，无需重启。修改端口要先停止服务。「重新生成」会使旧本地密钥立即失效，请同步更新所有客户端。

**安全提示**：本地服务使用明文 HTTP，允许浏览器跨域请求。只在可信局域网使用，不要映射到公网。知道本地密钥的设备可以消耗上游额度。不要分享密钥、配置文件或含密钥的截图。

### Python SDK 示例

把示例地址改为界面显示的地址。在客户端设置环境变量 `YUANXI_LOCAL_KEY` 为复制的本地密钥，或在交互环境中安全地提供该值。

```python
import os
from openai import OpenAI

client = OpenAI(
    base_url="http://192.168.1.20:8888/v1",
    api_key=os.environ["YUANXI_LOCAL_KEY"],
)
reply = client.chat.completions.create(
    model="auto",
    messages=[{"role": "user", "content": "你好"}],
)
print(reply.choices[0].message.content)
```

### curl 示例

将占位内容换成本地密钥。Windows 命令提示符中可使用 `curl.exe`。

```sh
curl -H "X-Api-Key: 替换为本地密钥" "http://192.168.1.20:8888/v1/models"
```

`GET /health` 不需要密钥，仅返回本地服务状态。`GET /v1/models`、`POST /v1/chat/completions` 和 `POST /v1/embeddings` 都需要本地密钥。对话传入 `stream: true` 时返回 SSE 数据，以 `data: [DONE]` 结束。

## 配置与备份

- Windows：`%APPDATA%\YuanxiAPI\config.json`。
- Linux / macOS：`~/.config/yuanxi-api/config.json`，设置 `XDG_CONFIG_HOME` 后改用该目录下的 `yuanxi-api/config.json`。
- 可用 `YUANXI_API_CONFIG` 指定完整配置文件路径。修改约半秒后自动保存，退出前再次保存。损坏的文件会备份为 `config.json.bak` 并恢复默认配置，此时需更新客户端密钥。

本地密钥和自定义上游密钥都以明文保存在本机配置中，界面遮罩不等于加密。请保护电脑账户和备份，不要把配置放进共享目录或版本库。

## Windows 打包与开发验证

在 Windows 上安装 Python 3.12（含 Tk），双击 `build.bat`。脚本准备依赖，用 PyInstaller 生成无控制台的目录版 `dist\YuanxiAPI\元析API.exe`。请把整个 `dist\YuanxiAPI\` 一起压缩分发，包括 `_internal`。重新打包前请关闭正在运行的发布版。

开发环境中可运行 `.venv/bin/python -m yuanxi_api --help`，无需显示器。已装好 pytest 后，在项目目录运行 `.venv/bin/python -m pytest -q`；Windows 将解释器路径换成 `.venv\Scripts\python.exe`。测试使用模拟上游，不需要外网或图形桌面。

### 自定义应用图标

运行 `build.bat` 前，将图标命名为 `YuanxiAPI.ico`，放在项目根目录（与 `build.bat` 同级）。建议使用包含 256×256 像素及多种较小尺寸的 ICO 文件。打包后，图标会显示在 EXE 文件、应用窗口和 Windows 任务栏上。

脚本按顺序查找 `YuanxiAPI.ico`、`app.ico`、`assets\YuanxiAPI.ico`，未找到时仍会使用默认图标完成打包。

## 常见问题

- **端口已被占用？** 停止占用该端口的程序或换一个 1–65535 的可用端口，再启动服务并更新客户端地址。
- **其他设备连不上？** 确认服务正在运行、双方在同一局域网、选择了正确网卡的地址，检查防火墙和路由器的设备隔离。可先在浏览器打开 `http://服务电脑地址:端口/health`。
- **模型列表为空？** 清空搜索框，点击「测试连通性」。自定义上游请检查地址、密钥和模型权限；免费内置网关可能暂无可用免费模型。
- **对话超时或返回 429？** 免费内置网关可能限速、限制额度或临时不可用，请稍后重试或切换上游。推理模型首个响应可能较慢。
- **提示密钥无效？** 先检查客户端是否用了当前本地密钥；若「测试连通性」也失败，再检查自定义上游的密钥和权限。
