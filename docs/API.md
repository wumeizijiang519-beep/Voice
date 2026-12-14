# 本机 API 与架构

服务默认 `http://127.0.0.1:7860`，单进程、单推理线程。页面通过同源 API 访问本机文件；没有第三方语音接口。配置文件为项目根目录 `.env`，已有进程环境变量优先于 `.env`。

## 接口

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/health` | 查看模型配置、是否加载、队列长度、是否要求密钥 |
| GET | `/api/profiles` | 本机音色列表 |
| POST | `/api/profiles` | multipart：`audio`、`name`、`transcript` |
| GET | `/api/profiles/{id}/audio` | 试听规范化参考 WAV |
| DELETE | `/api/profiles/{id}` | 删除音色及参考音频；活跃任务占用时拒绝 |
| GET | `/api/jobs` | 最近任务列表 |
| POST | `/api/jobs` | 提交合成任务 |
| GET | `/api/jobs/{id}` | 进度及状态 |
| POST | `/api/jobs/{id}/cancel` | 取消排队任务；正在合成时在分段边界取消 |
| GET | `/api/jobs/{id}/audio` | 已完成的 WAV |
| GET | `/api/jobs/{id}/metadata` | 已完成任务的 JSON 参数记录 |

声音样本为 3–30 秒、最多 30 MiB；逐字稿 1–2000 字符。录音导入只是解码、检查与保存，第一次生成才加载模型、提取音色提示。原始上传临时文件随请求结束清理，保留的是单声道 24 kHz 参考 WAV。没有降噪、自动转写或自动截词；逐字稿由用户核对。

任务请求：

```json
{
  "profile_id": "<POST /api/profiles 返回的 id>",
  "text": "今天的天气很好，我们继续学习。",
  "language": "Chinese",
  "seed": 42,
  "temperature": 0.9,
  "chunk_chars": 180,
  "pause_ms": 220
}
```

`language`：`Chinese` / `English` / `Auto`；`seed`：0–2147483647；`temperature`：0.5–1.0；`chunk_chars`：120/180/240；`pause_ms`：0–800；文本最多 5000 字符。字符数包含标点，英文按字符计数，不是按单词。

轮询返回 `queued`、`running`、`completed`、`failed`、`cancelled`。`progress` 反映分段推进，不是准确剩余时间；首次下载及模型载入耗时不一定能预测。取消不能立即中断正在运行的 GPU kernel 或权重下载，会在下一安全边界生效。

配置了 `VOICEPQR_API_TOKEN` 时，除健康检查外 API 需要 `Authorization: Bearer <token>`。网页只在当前会话保存令牌，音频也用带鉴权的 fetch 获取。默认本机模式无需密钥，不开放跨站请求。不要把令牌放进 URL。项目不提供云端部署操作指南。

## 模块职责

| 文件 | 作用 |
| --- | --- |
| `src/voicepqr/audio.py` | 有界解码、参考录音检查、重采样、音频拼接 |
| `src/voicepqr/text.py` | 保守文本清理与按标点分段；不擅自改写文案 |
| `src/voicepqr/engine.py` | Qwen 官方接口适配、音色提示缓存、生成参数与记录 |
| `src/voicepqr/storage.py` | 原子 JSON 文件、UUID 路径、目录锁与历史管理 |
| `src/voicepqr/jobs.py` | 有界队列、取消、重启中断处理 |
| `src/voicepqr/web.py` | 本机页面、API、文件大小/同源/鉴权约束 |
| `src/voicepqr/cli.py` | 启动、诊断、下载、离线激活、命令行合成 |

克隆使用 `create_voice_clone_prompt(ref_audio=(waveform, sr), ref_text=..., x_vector_only_mode=False)`，然后把 prompt 传给 `generate_voice_clone(..., non_streaming_mode=True)`。不接受 URL 参考音频，不读取任意外部 pickle，不虚构 Base 模型的情绪 `instruct` 参数。

音色提示最多缓存 4 份，存在进程内存中。关闭服务释放缓存；磁盘上仍保留音色档案，除非你主动删除。输出音频按模型返回的实际采样率保存为 PCM16 WAV，分段边缘仅做短淡入淡出，避免拼接爆音，不改变语速。

## 持久化与容量

`data/` 可通过 `VOICEPQR_DATA_DIR` 改到其他**本机非同步目录**。同一目录不能同时运行多个服务或多个 Uvicorn worker。最多 32 份音色、8 个活跃任务，保留最近 100 条任务；旧结果会被清理，请另存重要作品。

崩溃/断电时未完成任务在下次启动标记为失败，不自动重复推理。JSON 原子替换避免半写文件。删除音色不会自动删除已经完成的输出音频；参考音频与结果均是私密数据，Git 忽略并由提交门禁检查。

## 与真实模型有关的测试边界

工程测试可在没有 PyTorch、没有模型权重的环境运行。引擎契约测试检查传给官方 API 的字段、缓存、返回采样率、取消清理等；它不能证明实际音色相似度。GPU 安装后用 `voicepqr doctor` 检查导入，再用自己的录音做短句试听，才完成本机验收。
