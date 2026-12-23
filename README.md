# Qwen4-35B-A3B Vision-Tuned · Windows 本地部署

**RTX 5060 8GB｜128K 上下文｜NVFP4 专家｜Q8_0 PLE｜INT8 KV｜MTP8｜动态视觉**

面向单张 Blackwell 显卡的 Windows 部署包。随包提供 Basalt 0.10.0 定制引擎、服务端、包含 40 × 256 个专家排名的初始档案和锁定的 Python 依赖。模型按固定版本从 Hugging Face 下载并在本地合成。Q8_0 只描述 PLE 嵌入表。

## 首次运行

1. 使用 Windows 11 x64、单张计算能力 12.0 的 NVIDIA GPU 和支持 CUDA 13 的驱动。参考机为 Core Ultra 7 270K Plus、RTX 5060 8GB、48GB DDR5-6400。其他 CPU 尤其缺少 AVX-VNNI-INT8 的机型未验证。请先确认 nvidia-smi 正常。
2. 通过 Code → Download ZIP 获取完整仓库并解压到可写的短路径，例如 D:\VisionTuned。保留内层 vision-tuned-win64.zip。建议准备 115 GiB 以上空闲 SSD 空间，关闭其他推理服务，确保启动前至少有 6800 MiB 显存可用。
3. 双击 **Deploy.cmd**。它会校验引擎和专家档案，下载 uv、Python 3.12 环境、CUDA 动态库及约 56 GB 原始权重，并生成约 41.6 GiB 的合包。需要能访问 GitHub、PyPI 和 Hugging Face。首次合包会校验各段和张量，耗时取决于网络和磁盘。
4. 窗口显示 18747 地址后，在另一个窗口运行 **Test.cmd**。首次推理会加载模型。以后双击 **Start.cmd** 即可。结束当前请求后在启动窗口按 Ctrl+C 停止。

想先检查环境而不下载模型，可在项目目录执行以下命令。

~~~powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Install.ps1 -RuntimeOnly
~~~

## 接入客户端

| 项目 | 值 |
|---|---|
| 协议 | OpenAI Chat Completions |
| Base URL | http://127.0.0.1:18747/v1 |
| 模型 ID | Qwen4-Thinking-Q8-PLE-128K-Vision-Tuned |
| API Key | 本机代理不校验，客户端必填时用 local |
| 图片 | image_url 支持 Base64 data URL，整个请求限制 64 MiB |

18746 是后端路由，18747 是思考代理。服务绑定本机，无需开放公网端口。代理强制思考并设置 temperature=1、top_p=0.95、top_k=20。模型列表由代理生成，不能代替推理验收。

## 配置与复测

| 参数 | 本机设置 |
|---|---|
| 上下文 / GPU 常驻 KV | 131072 / 20480，输入、思考和输出共享窗口 |
| MTP | 最多 8 token 验证，草稿窗口 32768 |
| CPU 专家计算 | 18 workers，预填充 CPU 占比 0.55 |
| 热专家槽 | 自动计算，参考机曾得到 2210 槽 |
| 会话缓存 | 从 4096 token 起，磁盘预算 12 GiB |

参考机历史记录中，冻结引擎在温度 0 的 code_1024 测试达到 184.9 tok/s，加权生成 165.33 tok/s。以上是历史测试结果，未测得相同速度下的满窗性能。日常代理使用不同采样参数。初始档案不含个人训练历史，缓存、CPU、输入和投机接受率都会影响结果。Test.cmd 报告端到端时间，包含预填充和加载时间。

[基础配置](Configs/ple8-stable-base.json) 经 [启动脚本](Scripts/PLE8-run.py) 覆盖。适配其他 CPU 时可单独调整 pool-workers 并复测。不要直接修改每次启动都会生成的 Logs/ple8-ple8-live/router.json。

## 排错

- GPU busy 时，先确认没有其他实例。运行后显存余量低于 6800 MiB 属正常现象。
- 端口冲突时检查 18746 和 18747。模型加载失败时查看 Logs/ple8-ple8-live/server.log。
- 首次缺少 Window-Tuned-live.prof 时会自动使用随包的 NVX_Window.prof。后续学习结果、对话缓存及日志保留在本地，不要公开上传。
- 网络中断后重新运行 Deploy.cmd。分片下载通过 .ranges.json 续传。校验失败时将损坏的分片及配套进度文件一起移到别处再试。
- 合包中断时先确认没有构建进程，再将 Models/Basalt/ple8 下未完成的 .partial 移走。保留校验过的基础包及 Q8 表即可重新合成。

## 来源和范围

- [Basalt](https://github.com/jesdga95/basalt) 提供推理框架。参见 [MIT 许可](engine/LICENSE) 和 [第三方声明](engine/THIRD_PARTY_LICENSES)。本包提供冻结的 Windows 二进制和 Python 服务源码，不含完整 CUDA 编译工程。定制涉及 CPU 专家路径、L0 异步 PLE 与显存规划。
- [NVFP4 基础包](https://huggingface.co/jesdga/Qwen4-35B-A3B-Basalt) 与 [Unsloth Q8_0 表](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF) 按各自条款使用。固定版本和 SHA-256 见 [基础清单](Configs/basalt_manifest.json) 和 [表下载脚本](Scripts/Fetch-PLE8.py)。
- [安装脚本](Install.ps1) 从官方发布下载 uv 和 llama.cpp 分发的 CUDA 运行库，校验 SHA-256。无需安装完整 CUDA Toolkit。

## 本地复现记录

使用已有原始权重重新合包，逐张量校验通过。合包 SHA-256 与参考机日用模型一致。

~~~text
C0CD8C6BF9D9C6A7C5B6080036EC55D03543DDDA7F36F641A45398CF4886E5FD
~~~

从 Git 导出到独立目录，使用已校验的下载缓存和重建模型，在临时端口运行 Test.cmd 对应的测试。文字题返回 42，动态视觉识别随机六位数字正确。服务端记录的生成速度分别为 88.7 和 107.3 tok/s，生成长度为 56 和 111 token。该测试检查基本功能，未覆盖从公网完整下载权重、其他硬件和 128K 满窗推理。

随包的 basalt-vision.exe 来自 Basalt 0.10.0 Windows x64，供 CPU 视觉路径使用。本次图像验证使用 dynamic 模式。
