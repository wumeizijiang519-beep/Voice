# 交付验证记录

日期：2026-12-15（Asia/Shanghai）。应用版本：0.1.0。

**已验证工程功能；没有把工程测试当成真实音色试听。** 当前开发环境为 Linux、Python 3.12.16，没有 RTX 3070，也没有用户参考录音。输入音频全部是临时生成的测试信号，模型推理使用明确的替身。

## 已执行并通过

| 检查 | 结果 | 能证明什么 |
| --- | --- | --- |
| `python -m pytest -q` | **96 项通过** | 音频边界、文本分段、引擎接口契约、API、持久化、CLI、隐私门禁 |
| `node tests/frontend.test.cjs` | **8 项通过** | DOM 替身中的异步状态、录音最终化、取消、鉴权音频乱序、断线恢复 |
| `python -m ruff check src tests scripts` | 通过 | Python 静态问题检查 |
| `node --check src/voicepqr/static/app.js` | 通过 | JavaScript 语法 |
| `bash -n scripts/install.sh scripts/start.sh .githooks/pre-commit` | 通过 | Bash / hook 语法 |
| `python -m pip install -e '.[dev]'` | 通过 | 本项目基础包可安装 |
| `python -m pip wheel . --no-deps` | 通过，检查含 4 份网页静态资源 | 安装包包含完整网页，不只是 Python 后端 |
| `pip install --dry-run --ignore-installed -e '.[tts,modelscope]'` | 解析通过 | 在当前 Linux/Python 环境可找到满足约束的推理依赖组合；未实际安装/执行 GPU 依赖 |
| `python scripts/check_private_files.py --all-tracked` | `no-private-data` | 本次暂存对象未含被规则识别的私人音频、权重、私有目录与二进制 |

测试出现 2 条第三方弃用提醒（AnyIO 的 pytest 接口、Starlette 的 HTTPX 测试客户端），不影响本次通过结果；没有隐藏失败项。

## 实际 TCP HTTP 冒烟测试

`tests/test_cli.py` 会启动真实 CLI 服务子进程，使用同一测试环境内的回环 TCP 访问，而非仅使用 TestClient。流程：

启动服务 → `/api/health` → 网页 → 上传临时正弦测试信号与测试逐字稿 → 排队 → 显式 mock 引擎生成测试音调 → 下载 WAV 和 JSON → 关闭服务。

这验证了 CLI 入口、Uvicorn 监听、路由、文件传输、队列及下载的接通。**mock 不会克隆声音，也不会在真实引擎出错时自动启用。**

## 关键回归覆盖

- 不同音频采样率、立体声转单声道、过长/过短/静音/损坏文件、削波提示。
- 使用本机 FFmpeg 真正解码临时 M4A 和 WebM 测试文件。
- 分段不丢字、保留标点和常见小数，输出使用模型返回的采样率。
- 向上游传递 `x_vector_only_mode=False`、准确逐字稿和正确生成参数；缓存按录音哈希及逐字稿失效。
- API 上传体积上限，包括没有 `Content-Length` 的流式请求；路径穿越、同源、Host、Bearer 文件访问约束。
- 队列上限、取消与删除音色竞态、断电/退出恢复、多进程使用同一数据目录被拒绝。
- `download --activate` 在模拟下载成功后保留原 `.env` 自定义项、写入本地目录并离线；失败不激活。
- CLI 不覆盖输入录音或文本，已有结果需要明确 `--overwrite`。
- Git 扫描读取暂存 blob，而非工作树替代品；改扩展名的 WAV、NumPy、pickle、权重、压缩包与私有目录被拒绝。
- 网页上传成功后不因一次刷新失败误报失败；录音结束前不允许启动另一轮录音；迟到的旧音频响应不会覆盖新选择。

已下载并检查官方 `qwen-tts==0.1.1` wheel 中实际函数签名，与本项目适配器一致；这仍不是运行真实权重的替代证据。

## 尚未验证

- **Win11 + RTX 3070 的真实模型加载、显存峰值、合成速度。** 当前环境无法执行你的 PowerShell 与 GPU。
- **用户个人音色相似度、自然度、中文发音与长文稳定性。** 用户选择后续只在自己电脑导入声音，本次没有接收录音。
- **真实浏览器麦克风设备和页面视觉布局。** 可用浏览器无法访问执行环境的本机监听端口；已完成静态检查、DOM 替身回归和 HTTP 验证，未声称完成浏览器端到端录音实测。
- Docker 镜像构建与 GPU 容器运行。仓库提供的是可选本机示例，主流程不需要 Docker。

仓库中的 GitHub Actions 配置在 Ubuntu / Windows 上重复基础测试，不下载模型或接触用户声音；远程运行结果以仓库 Actions 页为准，不能由这份本地记录推断。

首轮远端 Ubuntu 检查通过，Windows 检查发现错误路径的中文编码断言不兼容：文件已被正确拦截，但测试没有识别转义显示。后续保留严格的文件名等值校验，改为解码 JSON 引号路径，并增加 ASCII/UTF-8 两种编码回归；提交钩子启用 Python UTF-8 模式。隐私扫描规则没有放宽。CI 还会用 Windows 自带 PowerShell 解析安装与启动脚本，语法通过不代表已实际完成 GPU 安装。

## 你在本机完成最后一轮验收

1. 在非网盘同步目录安装项目，下载模型并执行 `--activate`。
2. `voicepqr doctor` 检查模型依赖和 GPU；确认不是 `mock`。
3. 断开网络，打开本机网页，录一份 10–15 秒干净样本，填写准确逐字稿。
4. 用 30–80 字中文生成，先确认文字完整、无明显错读，再听音色。显存不足时切 0.6B 重启。
5. 使用第二份不同参考生成同样内容，对比自然度和相似度；满意后再生成长文。
6. 下载需要保留的音频，确认文件仍位于自己的本地磁盘。不要把声音文件发给聊天或加入 Git。
