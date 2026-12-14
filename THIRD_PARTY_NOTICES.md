# 第三方组件与许可

VoicePQR 是独立应用，不隶属于 Qwen 团队，也不重新分发模型权重。

| 组件 | 用途 | 上游许可 / 来源 |
| --- | --- | --- |
| Qwen3-TTS / qwen-tts 0.1.1 | 音色提示提取与语音合成 | [Apache-2.0，官方仓库](https://github.com/QwenLM/Qwen3-TTS) |
| Qwen3-TTS-12Hz-1.7B-Base | 默认声音克隆模型 | [Apache-2.0，模型卡](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base) |
| Qwen3-TTS-12Hz-0.6B-Base | 较小模型 | [Apache-2.0，模型卡](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base) |
| PyTorch / torchaudio | 推理计算 | [官方许可](https://github.com/pytorch/pytorch/blob/main/LICENSE) |
| FFmpeg / libsndfile / SoX | 本地音频解码 | 各发行版本保留各自许可证；由用户通过系统包管理器安装 |

本项目不收集或上报你的参考录音、逐字稿、音色提示及合成结果。
第一次下载权重和安装依赖会访问对应软件源；模型完成下载后可从本地目录运行。
不要将个人录音、模型权重、`.env`、身份凭据提交至 Git。

请使用本人或获得授权的声音；对外发布时说明音频经过 AI 合成。
