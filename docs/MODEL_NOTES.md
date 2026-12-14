# 模型选择、能力边界与来源

核查日期：2026-12-15。本项目版本：0.1.0。

## 为什么默认使用 Qwen3-TTS Base

VoicePQR 面向“给自己的声音做一个可重复使用的中文合成器”。首版采用官方 `qwen-tts` Python 接口，默认加载 `Qwen/Qwen3-TTS-12Hz-1.7B-Base`。1.7B 是本项目优先提供的较大模型选项，0.6B 是较轻的备选；**这不等于已经在你的录音上证明 1.7B 一定更像，也不代表所有开源模型的质量排名**。

官方把 Base、CustomVoice、VoiceDesign 分为不同用途：[官方 README](https://github.com/QwenLM/Qwen3-TTS)；[1.7B Base 模型卡](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base)。

| 权重 | 用途 | 是否用于本项目的本人声音克隆 |
| --- | --- | --- |
| `Qwen3-TTS-12Hz-1.7B-Base` | 参考录音条件克隆 | 默认 |
| `Qwen3-TTS-12Hz-0.6B-Base` | 同类克隆，模型较小 | 可选 |
| `Qwen3-TTS-12Hz-1.7B-CustomVoice` | 官方预设说话人及风格控制 | 否 |
| `Qwen3-TTS-12Hz-1.7B-VoiceDesign` | 根据描述设计声音 | 否 |

模型名称中的 **CustomVoice 不表示任意上传的本人音色**。本项目调用 `create_voice_clone_prompt` 与 `generate_voice_clone`，这些接口要求 Base 权重。

## 固定的核心软件版本

| 组件 | 本项目版本 | 依据 |
| --- | --- | --- |
| Python | 3.12.x | 官方 Qwen 示例推荐 3.12；本项目收窄到同一小版本范围 |
| qwen-tts | 0.1.1 | [PyPI](https://pypi.org/project/qwen-tts/0.1.1/) |
| transformers | 4.57.3 | [Qwen 官方依赖声明](https://github.com/QwenLM/Qwen3-TTS/blob/main/pyproject.toml) |
| accelerate | 1.12.0 | 同上 |
| torch / torchaudio | 同为 2.9.1 | 本项目选择的匹配组合；[PyTorch 官方历史安装页](https://pytorch.org/get-started/previous-versions/#v291) |

PyTorch 2.9.1 官方为 Linux／Windows 提供 CPU、CUDA 12.6、12.8 等发行包。安装脚本支持 `cpu`、`cu126`、`cu128`，不安装 torchvision，因为本应用不需要它。核心推理版本固定；Web 与音频处理依赖也固定到本次工程测试使用的版本，librosa 限定在 0.11 系列。所有间接依赖尚未生成跨平台完整锁文件；首次在你的 GPU 上运行仍需验证。

## 实际使用的克隆方式

应用先检查音频，再把波形与逐字稿交给模型创建参考条件。后续文本生成复用该条件。默认保留参考语音及文字的 ICL 信息；官方支持只用说话人向量的方式，但其 demo 提醒质量可能下降。[官方推理源码](https://github.com/QwenLM/Qwen3-TTS/blob/main/qwen_tts/inference/qwen3_tts_model.py)；[官方 demo](https://github.com/QwenLM/Qwen3-TTS/blob/main/qwen_tts/cli/demo.py)。

模型生成存在随机性。种子用于方便同一环境下比较，不保证跨 GPU、PyTorch 版本或注意力实现逐采样点一致。长文本采用分段生成，可能出现跨段语气变化，需听后选择参考片段与标点。

本项目使用 SDPA 作为默认注意力实现，减少额外编译依赖。官方底层模型声明支持 SDPA；FlashAttention2 可以作为有经验用户的选配，不能在不兼容硬件或 FP32 模式下直接启用。[底层实现](https://github.com/QwenLM/Qwen3-TTS/blob/main/qwen_tts/core/models/modeling_qwen3_tts.py)。

以下内容不属于当前完成的能力：

- 任意指定本人克隆音色的情绪、口音或实时唱歌。
- 边输入一个字边向浏览器返回连续低延迟音频。当前官方 Python 克隆方法返回完整片段，`non_streaming_mode` 的名字也不等于真正的音频流式接口。
- 根据声纹确认上传者身份；电平统计、静音提示也不是声纹认证或背景噪声检测模型。
- 已经在用户真实声音上测得的相似度、自然度或生成延迟。

## 下载体积与运行预算

官方 1.7B Base 仓库当前约 **4.54 GB**，其中本体权重约 3.86 GB，仓库还包含语音 tokenizer 等文件。[官方文件列表](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/tree/main)。本地下载需要保留完整子目录，不能只取顶层 safetensors。

**下载体积不是推理显存。** 目前按你的 Win11、RTX 3070（先按 8 GB 预算，仍以本机显示为准）设计本机流程。可以先尝试 1.7B、10–15 秒参考和不超过 120 字的短文本；不保证 1.7B 与 SDPA 在 8 GB 上一定可用，显存不足时切换 0.6B。实际占用受参考时长、目标文本长度、精度、生成上限及其他 GPU 进程影响。

12 GB 及以上显存、32 GB 系统内存和 20–30 GB 可用磁盘是更宽裕的项目预算建议，不是官方最低要求、实测峰值或购买建议。无需为了首轮试听先换电脑；优先在你自己的 3070 上验证。CPU 路径用于兼容和低频使用，不承诺实时速度。

模型 ID 默认指向上游当前版本。需要可复现模型版本时，设置 `VOICEPQR_MODEL_REVISION` 为官方 Hugging Face 仓库实际存在的 commit，或明确使用自行保留的本地完整 snapshot。不要把第三方同名模型、量化包或云 API 当作本项目已经测试的替代品。

本项目按“声音只留本机”运行：首次联网下载公开权重，随后使用本地目录与 `HF_HUB_OFFLINE=1`、`TRANSFORMERS_OFFLINE=1` 关闭运行时模型下载。`voicepqr download ... --activate` 会完成这些配置；下载命令只处理公开模型，不读取录音或数据目录。应用不调用云端音频合成接口，安装／启动脚本关闭 Hugging Face 遥测和 Gradio 分析。个人参考录音、音色资料、输出和逐字稿都属于本机私有数据，GitHub 只备份程序代码。

## 为什么不在首版同时打包四套引擎

| 候选 | 与需求相关的特点 | 本项目决定 |
| --- | --- | --- |
| Qwen3-TTS Base | 官方 pip 接口、参考稿条件克隆、可缓存提示 | 首版默认，简化安装与维护 |
| CosyVoice3 | 官方推荐 `Fun-CosyVoice3-0.5B-2512`，另有 RL 变体；依赖源码及子模块 | 后续可用同一人声做 A/B，不在本环境中混装 |
| IndexTTS2.5 | 官方已发布 2.5；情绪、语速与发音控制更丰富 | 用户需要配音表演控制时，再做独立后端 |
| F5-TTS | 成熟的流匹配方案；有分段推理工具 | 可作对照，但官方预训练权重含非商用许可限制 |

比较依据：[CosyVoice 官方仓库](https://github.com/QwenAudio/CosyVoice)、[CV3 模型卡](https://huggingface.co/FunAudioLLM/Fun-CosyVoice3-0.5B-2512)、[IndexTTS 官方仓库](https://github.com/index-tts/index-tts)、[F5-TTS 官方仓库](https://github.com/SWivid/F5-TTS)。这张表描述接口与部署取舍，没有把不同论文的指标混合成统一质量排行榜。

## 许可证与验证状态

VoicePQR 自有应用代码采用仓库中的 MIT 许可。Qwen3-TTS 代码与所选 Base 权重使用 Apache-2.0，其许可仍独立适用。[代码许可](https://github.com/QwenLM/Qwen3-TTS/blob/main/LICENSE)；[模型卡许可标记](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base)。模型权重没有随本仓库重新分发。

F5-TTS 的 MIT 代码许可不等于其官方预训练权重的 CC-BY-NC 许可。IndexTTS 使用 bilibili 自有模型使用许可；如未来换引擎，应重新查阅对应权重版本的许可。

工程测试可验证输入边界、任务流程和 API 行为；只有真实模型、真实 GPU、真实人声合成才能验证音色效果。**Windows GPU 安装与真实模型推理、Docker GPU 执行和用户个人音色效果尚未在本交付环境完成验证。** 仓库另外在 Windows / Ubuntu 上运行基础 CI，具体结果见 Actions 页。测试使用的替代后端会明确标注，不能作为可试听克隆结果交付。具体本次工程测试记录见 [验证记录](VALIDATION.md)。
