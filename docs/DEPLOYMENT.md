# Win11 + RTX 3070：只在自己的电脑合成

**推荐流程：下载代码 → 本机安装 → 下载公开模型并启用离线使用 → 打开 localhost 网页 → 录制并试听。** 不需要 Docker、云服务器或把人声发给 ChatGPT。下面以你的 Win11、RTX 3070 为主；显存先按 8 GB 预算，具体以 `nvidia-smi` 显示为准。

本项目没有在你的 3070 上完成真实 GPU 测试。1.7B 与 SDPA 是否适合你的可用显存，需要先跑短句；如果显存不足，改用 0.6B。[模型说明](MODEL_NOTES.md)

## 1. 下载代码并准备环境

在 PowerShell 中把仓库克隆到**没有云同步的本地目录**，例如 `D:\Projects` 下。不要把个人数据目录放在 OneDrive、网盘同步文件夹或 GitHub 提交范围内。

```powershell
git clone https://github.com/wumeizijiang519-beep/Voice.git
cd Voice
```

需要 Python 3.12 64 位、Git、兼容 RTX 3070 的 NVIDIA 驱动，以及 FFmpeg。现有 Python 不用卸载，安装脚本优先调用 `py -3.12`。

下载入口：[Python 官网](https://www.python.org/downloads/)、[Git for Windows](https://git-scm.com/downloads/win)、[FFmpeg 官方下载页](https://ffmpeg.org/download.html)、[SoX 项目页](https://sox.sourceforge.net/)。把 FFmpeg 与 SoX 的可执行程序目录加入 PATH 后，重新打开 PowerShell。FFmpeg 用于手机 M4A、浏览器录音等格式；Python 的 `sox` 包不等于系统 SoX 程序。

先检查：

```powershell
py -3.12 --version
nvidia-smi
ffmpeg -version
```

关闭占显存的游戏和其他模型服务。RTX 3070 的总显存不等于此时可用的显存。

## 2. 一次安装，之后只启动

```powershell
.\scripts\install.ps1 -Torch cu128
```

脚本将软件包装进仓库内 `.venv`，保留已有 `.env`，不自动装系统组件或显卡驱动。在 Git 克隆仓库中，会启用 `.githooks` 的提交检查，帮助拦截个人音频等文件进入 Git。安装／启动进程关闭 Hugging Face 遥测和 Gradio 分析。

如果本机驱动与 cu128 不兼容，先按 NVIDIA／PyTorch 文档确认驱动支持情况；也可选 `-Torch cu126`。PyTorch 2.9.1 的两种官方发行包都存在，选项是运行兼容性，不是音质档位。[PyTorch 官方历史安装页](https://pytorch.org/get-started/previous-versions/#v291)

若 PowerShell 提示执行策略限制，先检查本仓库脚本内容，再只为**本次进程**设置 RemoteSigned，不修改全局策略：

```powershell
powershell -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\install.ps1 -Torch cu128
```

如果使用 ZIP 下载且被 Windows 标记，需要按本机策略解除已核查脚本的下载阻止。受学校或公司管理的电脑应使用其允许的安装方式。

脚本不会自动删除已有环境。如果 `.venv` 不是 Python 3.12，请把旧环境移到另一个目录后重新安装。

## 3. 下载公开权重并自动启用离线运行

**这一步需要联网，下载的是公开模型，不会使用或上传你的录音。** 建议在录制个人声音之前完成。

先尝试 1.7B：

```powershell
.\.venv\Scripts\voicepqr.exe download --size 1.7B --source huggingface --output models/qwen3-tts-1.7b --activate
```

`--activate` 在下载成功后只更新项目 `.env` 的模型路径、离线开关及禁遥测设置，保留其余设置。随后程序使用本地权重；你可以断网再启动、试听。此下载命令会临时允许取得公开模型文件，不读取个人参考录音、逐字稿或数据目录。

1.7B 官方完整模型仓库约 4.54 GB，Python 与 PyTorch 环境还需要额外空间。建议留 20–30 GB 本地磁盘余量，这是项目预算建议，不是官方最低要求。[官方文件目录](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/tree/main)

如果访问 Hugging Face 不方便，使用 Qwen 官方列出的 ModelScope 渠道：

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[modelscope]"
.\.venv\Scripts\voicepqr.exe download --size 1.7B --source modelscope --output models/qwen3-tts-1.7b --activate
```

模型目录必须完整，包含 `speech_tokenizer` 等子目录。不要只复制顶层单个权重文件。[Qwen 官方下载说明](https://github.com/QwenLM/Qwen3-TTS)

### 离线配置的含义

激活后 `.env` 使用本地绝对模型路径，并设置：

```dotenv
HF_HUB_OFFLINE=1
TRANSFORMERS_OFFLINE=1
HF_HUB_DISABLE_TELEMETRY=1
DO_NOT_TRACK=1
GRADIO_ANALYTICS_ENABLED=False
```

两个 offline 开关禁止 Hugging Face／Transformers 在合成时下载。它们不会补齐缺失文件，因此需要先成功下载。以后补下载 0.6B 时，再明确执行下载命令即可，无须手工改开关；下载完成后 `--activate` 会继续启用离线配置。

如果仓库目录本身受云同步，请把 `.env` 中的 `VOICEPQR_DATA_DIR` 改成不受同步的绝对路径，例如 `D:/VoicePQR_Private`。这个目录包含参考录音、逐字稿、音色资料与生成结果。

## 4. 启动并合成第一句

```powershell
.\scripts\start.ps1
```

浏览器打开 **http://127.0.0.1:7860**。保持默认监听地址，不要改成 `0.0.0.0`，无需路由器端口映射或公网地址。网页所说的“上传”仅指浏览器向这个本机程序传文件。

1. 用网页麦克风录制一段 10–15 秒自然人声，或选择电脑上的录音文件。
2. 填入实际说出的逐字稿，保存音色，听一遍参考录音。
3. 第一次使用默认参数，输入不超过 120 字的新文本，生成后试听。
4. 比较音色、漏字重复与停顿，再逐渐加长文本。

可直接念的参考稿与试听方法见 [录音指南](RECORDING.md)。首次加载模型会比后续生成慢；网页启动成功并不意味着模型已完成加载。

关闭终端或按 `Ctrl+C` 停止服务。下次只需执行 `.\scripts\start.ps1`。若执行策略仍阻止脚本，可用：

```powershell
powershell -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\start.ps1
```

## 5. 3070 显存不足时切换 0.6B

不要把 1.7B 的下载大小当成显存占用。**1.7B + SDPA 在 8 GB 上能否运行未被保证**；关闭其他 GPU 程序仍出现 `CUDA out of memory` 时，优先切小模型。

先停止服务，再下载并激活：

```powershell
.\.venv\Scripts\voicepqr.exe download --size 0.6B --source huggingface --output models/qwen3-tts-0.6b --activate
.\scripts\start.ps1
```

国内渠道可将 `--source huggingface` 改为 `--source modelscope`。下载命令只访问公开权重，切换完成后恢复离线运行。用**同一参考、同一小段文字**比较；模型大小本身不能证明你这份录音的相似度，最终以试听为准。1.7B 与 0.6B 的文件都可以留在自己的电脑上。

## 6. CPU 与 Ubuntu／WSL2 备选

### Windows CPU

需要在其他没有 NVIDIA 的本机运行时：

```powershell
.\scripts\install.ps1 -Torch cpu
.\.venv\Scripts\voicepqr.exe download --size 0.6B --source huggingface --output models/qwen3-tts-0.6b --activate
```

在 `.env` 中设 `VOICEPQR_DEVICE=cpu`、`VOICEPQR_DTYPE=float32`，然后运行启动脚本。CPU 速度没有在你的电脑上测量，不承诺实时合成。

### 本机 Ubuntu／WSL2

你也可在同一台电脑的 Ubuntu／WSL2 运行，无需远程机器。先安装音频工具，命令由你在终端执行，脚本不会调用 sudo：

```bash
sudo apt-get update
sudo apt-get install -y ffmpeg sox libsndfile1
```

需要 Python 3.12 和 venv 支持。Ubuntu 24.04 可使用其 3.12；Ubuntu 22.04 如已有 Conda，可先 `conda create -n voicepqr-bootstrap python=3.12 -y`、`conda activate voicepqr-bootstrap`，再把下方安装命令加上 `--python python`。

```bash
bash scripts/install.sh --torch cu128
.venv/bin/voicepqr download --size 1.7B --source huggingface --output models/qwen3-tts-1.7b --activate
bash scripts/start.sh
```

WSL2 需要 Windows 主机的兼容 NVIDIA 驱动与 GPU 支持。先检查 WSL 内 `nvidia-smi`；不要在 WSL 中随意重装 Windows 显卡驱动。[NVIDIA WSL 指南](https://docs.nvidia.com/cuda/wsl-user-guide/index.html)

Linux 的程序路径是 `.venv/bin/voicepqr`，Windows 是 `.\.venv\Scripts\voicepqr.exe`。Linux 的 ModelScope 可选依赖用 `.venv/bin/python -m pip install -e '.[modelscope]'` 安装。下载、音频、输出都仍留在你自己的电脑上。

## 7. 命令行本机合成

参考音频和两个文本文件都放在本机不受同步的位置：`transcript.txt` 为录音逐字稿，`say.txt` 为要合成的新内容，文本编码选 UTF-8。Windows 示例：

```powershell
.\.venv\Scripts\voicepqr.exe synthesize --reference D:/VoicePQR_Private/sample.wav --transcript-file D:/VoicePQR_Private/transcript.txt --text-file D:/VoicePQR_Private/say.txt --output D:/VoicePQR_Private/output.wav --language Chinese
```

不要把这些个人素材放进 Git 提交。未激活虚拟环境时使用完整程序路径；激活后可以直接写 `voicepqr`。

## 8. Docker：只作本机可选方案

**你的 Win11 首次使用不需要 Docker。** 只有已熟悉本机 Docker GPU 环境时，再考虑本仓库示例。需要 Docker Compose、兼容 NVIDIA 驱动与 GPU 容器支持；[NVIDIA Container Toolkit 指南](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)。镜像构建和容器内 GPU 推理尚未在本交付环境实测。

Dockerfile 联网安装公开依赖，不包含录音或权重。先在本机把模型下载到 `models/qwen3-tts-1.7b`；Docker 会只读挂载 `models` 目录，并使用容器路径 `/app/models/qwen3-tts-1.7b`。小模型需在 `.env` 额外设置 `VOICEPQR_DOCKER_MODEL=/app/models/qwen3-tts-0.6b`。它不会改变 Windows 本机激活的绝对路径。

容器内部需要监听 `0.0.0.0`，所以应用要求至少 24 字符的访问令牌。可在自己的电脑生成：

```powershell
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
```

把生成值填入 `.env` 的 `VOICEPQR_API_TOKEN`。然后在本机执行：

```powershell
docker compose build
docker compose up -d
docker compose logs -f
```

Compose **只映射主机的 `127.0.0.1:7860`**，不开放公网。浏览器用相同的本机地址和你设置的令牌访问。容器强制开启模型离线模式，必须已经准备完整本地模型。不要将本套 Compose 部署到云服务器，这不符合本项目的个人声音保留位置要求。

录音与输出在本机 `voicepqr_data` 命名卷，模型缓存使用单独命名卷。`.env`、个人音频和数据目录不会进入镜像。停止用 `docker compose down`；保留个人资料时不要附加 `--volumes`，它会删除数据卷。

## 9. 常见问题与保留数据

| 情况 | 先做什么 |
| --- | --- |
| 网页打开但首个任务很久 | 检查终端的模型加载状态；先做不超过 120 字的短句 |
| `CUDA out of memory` | 关闭其他 GPU 程序，按第五节切 0.6B，缩短参考与目标文本后重试 |
| GPU 没被识别 | 执行 `voicepqr doctor`，检查是否装了 CPU wheel、驱动是否可用 |
| offline 模式提示模型文件缺失 | 执行公开模型下载命令，确认 `--activate` 成功和目录完整 |
| 提示缺少 FFmpeg | 安装后重开终端，或先使用标准 WAV／FLAC |
| 提示缺少 SoX | 安装系统 SoX，不能只安装同名 Python 包 |
| 录音超过 30 秒 | 手动截出完整的 10–20 秒，同步修改逐字稿 |
| 音色不像／吞字／重复 | 换干净参考，固定条件做 A/B，先核对逐字稿和读法 |
| 7860 被占用 | `.\scripts\start.ps1 -Port 7861`，打开对应 localhost 端口 |
| 查看环境信息 | `.\.venv\Scripts\voicepqr.exe doctor`，或附加 `--json` |

修改 `.env` 后重启。终端中已设置的同名环境变量优先于 `.env`，若配置没有生效，检查是否存在旧变量。

GitHub 只保存代码和文档，个人素材、音色资料、输出、`.env` 和权重受忽略规则及提交检查保护。需要备份自己的声音时，复制到**自己的本地磁盘**；不要为了“备份全部”执行强制加入 Git，也不要开启这些目录的网盘同步。已经启用同步的系统录音应用也应先检查其保存位置。[录音指南](RECORDING.md)
