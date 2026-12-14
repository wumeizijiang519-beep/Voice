# VoicePQR · 我的声音工作室

**用自己的录音，让文字以自己的音色说出来。参考录音、逐字稿、音色数据和生成音频仅保存在本机。**

本项目面向 **Windows 11 + NVIDIA RTX 3070** 的本地使用，也提供 Ubuntu 安装方式。主引擎为 **Qwen3-TTS-12Hz-1.7B-Base**，显存不足时可切换 **0.6B-Base**。中文优先，不需要先收集数小时数据或从头训练模型。

> 交付边界：工程测试使用合成测试信号和推理替身，覆盖真实文件/API/队列流程；开发环境没有 RTX 3070，也没有你的录音。尚未完成你的音色试听、GPU 显存实测或速度验收。代码直接接入官方克隆接口，不用测试音调冒充真实生成。参见 [验证记录](docs/VALIDATION.md)。

## 已实现

- **本地中文网页**：录音/选择音频 → 保存音色 → 输入文字 → 试听并下载 WAV。
- **录音导入**：WAV、FLAC、MP3；安装 FFmpeg 后可读 M4A、WebM 等格式。参考音频 3–30 秒，建议 10–20 秒。
- **录音检查**：时长、原始采样率、电平、削波和安静片段提示；不会把这些指标冒充声纹相似度或识别准确率。
- **准确逐字稿辅助克隆**：使用官方 ICL 克隆方式，音色提示仅在本机内存缓存。
- **长文本**：最多 5000 字符，按标点拆分，提供段间停顿、随机种子与生成参数；输出音频采用模型实际返回的采样率。
- **任务管理**：一个 GPU 工作线程，最多 8 个活跃任务，进度/取消/错误说明，重启可查看历史。
- **本机存储**：最多 32 个音色；保留最近 100 条任务，旧结果自动清理，请及时下载需要长久保存的作品。
- **可核对记录**：每次导出模型、参数、分段、耗时、版本与文件哈希的 JSON。
- **隐私防误传**：`.gitignore`、本地提交钩子、完整 Git 暂存对象扫描；仓库不包含声音数据和模型权重。

## Win11 + RTX 3070：从这里开始

### 1. 准备一次

安装 **Python 3.12（64 位）**、**Git for Windows**、**FFmpeg**、**SoX**，并确认 NVIDIA 驱动正常。在新的 PowerShell 窗口里检查：

```powershell
py -3.12 --version
git --version
ffmpeg -version
sox --version
nvidia-smi
```

安装来源、PATH 配置和常见错误见 [完整部署指南](docs/DEPLOYMENT.md)。FFmpeg 是读取手机 M4A 和网页录制 WebM 的关键依赖；没有时先使用标准 WAV。无需单独安装整套 CUDA Toolkit，也不强制编译 FlashAttention。

建议项目放在 `D:\AI\Voice` 这类**不受 OneDrive、网盘或自动同步软件管理**的目录。不要把 `data/` 放进同步盘。建议预留约 20 GB 磁盘空间，16 GB 以上系统内存、32 GB 更从容；这是工程预算，实际占用随环境变化。

### 2. 取代码并安装

```powershell
git clone https://github.com/wumeizijiang519-beep/Voice.git
cd Voice
powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1 -Torch cu128
```

脚本使用本项目 `.venv`，锁定 `qwen-tts==0.1.1` 和匹配的 `torch/torchaudio==2.9.1`，保留已有 `.env`，并在 Git 克隆目录中启用隐私提交钩子。这里只为当前脚本进程设置执行策略，不修改系统长期策略。

### 3. 下载公共权重，然后启用离线使用

国内网络可选 ModelScope：

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[modelscope]"
.\.venv\Scripts\voicepqr.exe download --size 1.7B --source modelscope --output models/qwen3-tts-1.7b --activate
```

也可以使用 Hugging Face：

```powershell
.\.venv\Scripts\voicepqr.exe download --size 1.7B --source huggingface --output models/qwen3-tts-1.7b --activate
```

**选一个下载源即可。**完整 1.7B Base 仓库约 4.54 GB（这是下载大小，不是推理显存）。`--activate` 会自动将 `.env` 的模型路径改为本地目录，并设置 `HF_HUB_OFFLINE=1`、`TRANSFORMERS_OFFLINE=1`；其他配置保留。下载操作只处理公共模型文件，不读取你的录音目录。

下载成功后，可断开网络再执行后续步骤。

### 4. 启动网页

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

在本机 Edge / Chrome 打开 **http://127.0.0.1:7860**。这是自己电脑的地址，不是云端站点。关闭时在 PowerShell 按 `Ctrl+C`。

### 5. 导入你的声音并试听

1. 点击 **“选择音频文件”**，或 **“直接录一段”**，录制 10–20 秒干净人声。
2. 填写录音的**准确逐字稿**，点击 **“保存我的音色”**。网页也有可复制的朗读示例。
3. 输入新的 30–80 字中文，选择 **中文**，首次测试将 **长文分段长度设为 120**，点击 **“用我的声音说”**。
4. 先听有无漏字、复读、发音错误，再比较音色；满意后下载 WAV。无需把录音发给 ChatGPT 或 GitHub。

## RTX 3070 的模型选择

先按 8 GB 显存作保守预算，实际型号请看 `nvidia-smi`。**本项目没有在你的 GPU 上实测，不能保证 1.7B + SDPA 一定放得下。**

| 选择 | 适用情况 | 建议 |
| --- | --- | --- |
| 1.7B Base（默认） | 优先试听较大模型的效果 | 先关闭占 GPU 的游戏/应用，用 10–15 秒参考、30–80 字短文测试 |
| 0.6B Base | 出现 CUDA out of memory，或希望更轻量 | 重新下载并激活，重启服务；不用重新录音 |

切换到小模型：

```powershell
# 先 Ctrl+C 关闭正在运行的网页服务，再执行：
.\.venv\Scripts\voicepqr.exe download --size 0.6B --source modelscope --output models/qwen3-tts-0.6b --activate
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

这条显式下载命令可以在已启用离线模式时下载另一份公共模型，完成后继续离线运行。若没装 ModelScope，将 `--source` 改为 `huggingface`。不会自动或静默切换模型。

## 怎样得到更好的效果

**录音内容和逐字稿往往比反复调参数更值得先检查。**录两份参考：一份自然说话、一份清晰朗读，使用相同的短文和种子试听比较。参考里带回声、配乐、噪声或夸张播音腔，模型可能把它们一同模仿。

默认使用完整音频＋逐字稿条件，不使用仅提取说话人向量的简化方式。温度 `0.9` 沿用上游默认，并不把“温度越低”宣称为“音质越高”。同一段可用种子 42、43 各生成一版，由你选更像自己的那版。

本版 Base 克隆没有任意情绪指令接口；想要平静、轻快或认真口吻，可以分别录对应语气的参考并保存为不同音色档案。多音字、数字、缩写和专业名词需要人工试听；必要时将 `3070` 写成“三零七零”等实际希望读出的文字。

详细操作见 [录音与试听指南](docs/RECORDING.md)；选型依据和能力边界见 [模型说明](docs/MODEL_NOTES.md)。

## 隐私设计

默认只监听 `127.0.0.1`，不提供云端合成 API，不加载外部网页字体、脚本或统计服务。推理只把本地波形数组和文本交给本地模型。模型权重准备好并激活离线模式后，运行不需要连接模型站点。

| 内容 | 默认位置 | GitHub |
| --- | --- | --- |
| 参考 WAV、逐字稿、音色元数据 | `data/profiles/<id>/` | 排除 |
| 生成 WAV、文本、任务记录 | `data/jobs/<id>/` | 排除 |
| 公共模型权重 | `models/` | 排除 |
| 访问密钥与本地路径 | `.env` | 排除 |
| 应用源码、示例朗读文本、文档 | 本仓库 | 备份 |

提交前可手动执行：

```powershell
.\.venv\Scripts\python.exe scripts/check_private_files.py --all-tracked
```

检查器读取 **Git 暂存对象本身**，包含扩展名、敏感目录、音频文件头与二进制检查。它用于防误传，不能阻止使用者主动跳过钩子、把逐字稿复制进普通文档或使用其他同步软件。不要关闭门禁或强制添加私人数据。

本项目不修改系统其他软件的同步、备份或网络设置；为了实现“声音只留本机”，你的录音原件、数据目录和下载位置都应避开云同步路径。

## 命令行 / 开发

```powershell
.\.venv\Scripts\voicepqr.exe doctor
.\.venv\Scripts\voicepqr.exe synthesize --reference recordings/me.wav --transcript-file recordings/me.txt --text-file examples/synthesis_text.txt --output outputs/demo.wav
```

网页和 CLI 使用同一引擎；API 见 [接口说明](docs/API.md)。本机 Ubuntu 安装以及可选同机 Docker 见 [部署指南](docs/DEPLOYMENT.md)。

不下载模型即可运行工程测试：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check src tests scripts
```

`VOICEPQR_BACKEND=mock` **只生成测试音调**，仅用于明确标注的工程测试；应用不会在真实模型失败时自动使用它。不要据此评估音质。

## 来源与许可

应用代码 MIT；模型及第三方组件保留各自许可，见 [第三方声明](THIRD_PARTY_NOTICES.md)。

- [Qwen3-TTS 官方仓库与克隆示例](https://github.com/QwenLM/Qwen3-TTS)
- [1.7B Base 模型卡](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base)
- [1.7B Base 完整文件目录](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/tree/main)
- [官方 qwen-tts 包版本及依赖](https://github.com/QwenLM/Qwen3-TTS/blob/main/pyproject.toml)
- [PyTorch 2.9.1 官方安装命令](https://pytorch.org/get-started/previous-versions/)

请使用本人或有授权的声音；公开传播时说明语音经过 AI 合成。
