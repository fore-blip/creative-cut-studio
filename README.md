# Creative Cut Studio · 电商短视频编导与审片工作台（多agent协同项目）

把活动简报、商品事实和一批已授权素材剪成两条可送审的 15 秒竖屏视频。运营确定受众、SKU、允许的卖点、有效期和实验变量；剪辑师可以定位问题、锁定满意的镜头、修改时间线并只重渲染受影响的片段。负责人确认送审并导出，是否投放另行决定。

**先看交付物**　[全景开场 A](delivery/A.mp4) · [特写开场 B](delivery/B.mp4) · [可编辑时间线](delivery/timeline.json) · [修订差异](delivery/changes.json) · [审片报告](delivery/review.json) · [验收结果](delivery/acceptance.json)

![原创测试卡的 A/B 双片回放、审片轨道和证据定位界面](docs/workbench.jpg)

## 在本机运行

需要 Python 3.10 或更新版本、含 libx264 的完整 FFmpeg、ffprobe，以及中文字体。macOS 可用 `brew install ffmpeg`；Ubuntu/Debian 可安装 `ffmpeg fonts-noto-cjk python3-venv`。Windows 可将 FFmpeg 的 bin 目录加入 PATH，在 PowerShell 中执行 `.venv\Scripts\Activate.ps1` 激活环境。离线规则模式只依赖已安装的本机软件。

```sh
git clone https://github.com/fore-blip/creative-cut-studio.git
cd creative-cut-studio
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m studio doctor
python -m studio serve
```

打开 [本地工作台](http://127.0.0.1:8765)。首次启动解包随附的审片项目，打开即能回放两版。数据保存在 runs/workspace；之后启动会恢复自己的工作进度。需要从原创素材重新走完整流程时运行以下命令：

```sh
python -m studio demo
python -m studio status
python -m studio serve --port 8765
```

FFmpeg 与 ffprobe 可通过环境变量 `FFMPEG`、`FFPROBE` 指定可执行文件；自定义中文字体使用 `STUDIO_CJK_FONT`。本项目使用 SQLite 与 Python 本地服务，页面直接从本机加载。

## 五分钟走完一次真实流程

1. 在**项目资料**核对模拟品牌「栖序 QIXU」标准款 QS-S01 的活动卡。受众是把电脑和支架一同装包的通勤人群。两版都回答「用完，支架怎么收？」。
2. 在**协作记录**查看编导的首稿、素材 Agent 拒绝 PRO-MACRO 的 SKU 依据，以及编导对标准款全景的追问。R0 保留当时的选镜提案。标准款 STD-WIDE 的原片为 1620×2880，原片第 30 到 119 帧的折合动作完整可见，并有裁切许可。B 从这 90 帧取 1080×1920 的区域，A 保留全景。
3. 在**审片台**切换到 R1。点击字幕遮挡问题跳到对应时间段，查看从 MP4 单独裁下的转轴区域。故障出现在共用折合段 3–7 秒，两个版本分别留有证据。
4. 切回 **R2**。差异记录只有 sub-fold 的字幕框位置，A/B 同步生效。画面、收包、结尾和声音均予以保留。选中镜头可查看来源、原片时间码和裁切依据，也可锁镜。
5. 点击**确认送审**或填写理由驳回。已确认的当前版本可下载 ZIP，内含 A/B 成片、主体、时间线、来源、抽帧、报告和修改记录。素材撤回或商品资料更新后需重新确认。首次打开保留“待人工确认”，可由实际负责人操作。

| 成片时间 | 画面 | 字幕与声音 |
|---|---|---|
| 0–3 秒 / 帧 [0,90) | A 桌面全景；B 同款折合特写 | 共享开场提问与同一音轨 |
| 3–7 秒 / [90,210) | 沿转轴折合 | 共享 |
| 7–12 秒 / [210,360) | 将支架收进通勤包 | 共享 |
| 12–15 秒 / [360,450) | 商品收尾 | 共享 |

## 三个 Agent 怎样工作

**素材 Agent** 读取原片、ffprobe 元数据与人工或制作记录，建立动作区间索引。SKU、授权和商品事实必须有来源。动作区间、用途、有效期、裁切授权、像素及边界先由程序校验。候选和缺镜都会进入事件记录。删掉可裁切镜头会得到「补拍标准款侧面折合动作，约 3 秒」。

**编导 Agent** 从受众与简报拟分镜，与素材索引并行。证据返回后才选择可渲染片段。两条画面轨各有开场，主体联动，字幕轨和音轨共享。修改绑定目标片段、基准修订和请求 ID；独立轨道的旧修改可以重对齐，同轨冲突需要重新选择。人工锁镜会阻止改写该段。

**审片 Agent** 打开已经输出的 MP4，按成片时间码抽帧、裁切动作区，与对应原片和字幕来源比较。规则逐帧核对 A、B 和独立主体，比较解码音轨。每处问题带版本、区间、证据、负责角色和修改建议。仅对有依据的自动改动执行返工，最多两轮，仍有争议交给剪辑师。

**渲染器** 以 JSON 时间线为输入，按源文件指纹、入出帧、剪裁、字幕、字体、编码参数生成片段缓存键。各片段独立编码，共用主体拼接一次，音轨只编码一次并复用。审片记录使用 FFmpeg 解码后的画面与音频。详情见 [时间线及编辑 API](docs/timeline.md) 和 [FFmpeg 滤镜文档](https://ffmpeg.org/ffmpeg-filters.html)。

## 离线规则与视觉模型

默认规则模式可在本机验收，画面使用原创程序动画，允许本地编辑、裁切与分发。折合、入包等动作的语义来自制作记录；独立成片抽帧、色彩标记、原片像素对照、逐帧一致性和音轨一致性在实际媒体上测量。[素材来源与授权](assets/README.md)

模型模式可接入支持图像输入的 Chat Completions 兼容端点。三个角色有各自的上下文、阶段工具和可见证据。素材员接收源片抽帧，编导接收经过校验的候选，审片员接收成片的首/中/末帧与独立动作裁切。工具执行在本机，模型的选镜和返工结果须经程序复核。会话保存角色、请求、工具结果、模型返回、用量与修订决策。

```sh
export CCS_BASE_URL='https://your-provider.example/v1'
export CCS_MODEL='your-vision-model'
# 将供应商凭证置于本机 CCS_API_KEY 环境变量中
export CCS_CALL_BUDGET=6
export CCS_MAX_TOKENS=1000
python -m studio import-pack examples/your-pack.json --mode model
```

价格由 `CCS_INPUT_USD_PER_M` 和 `CCS_OUTPUT_USD_PER_M` 设置，单位是每百万 token 的美元价格。使用本地视觉服务时可设本机端点。项目不随附密钥或实拍权利证明。替换素材及标注单位见 [实拍包导入说明](docs/material-pack.md) 和 [可填写的实拍素材清单](examples/real-footage/manifest.template.json)。

## 已测结果与业务评测

两条交付 MP4 均为 **1080×1920、30 fps、450 帧、15 秒**。前 90 帧画面逐帧有差异；两版后 360 帧均与独立共用主体逐帧相等；两条解码 PCM 的 SHA-256 相同。审片样本额外覆盖首版和修订版的 48 个成片位置。详细数据见 [成片报告](delivery/review.json) 和 [独立抽样核验](delivery/sample-audit.json)。

```sh
python -m studio verify
python -m unittest discover -s tests -v
python scripts/acceptance.py
python scripts/sample_audit.py
python scripts/model_contract.py
python -m studio.evaluate run examples/demo-pack.json --out runs/my-paired-test
```

配对评测工具为每份简报分别运行单 Agent 与三 Agent，保存相同素材的指纹、模型、调用上限、实际用量、两个架构的首版剪辑错误与盲审编号。按首次成片计，随附的离线测试卡在两个架构中各有 2 条首送样片，错用型号及无依据字幕均为 0。模型调用为 0。剪辑师修改分钟和首次通过数留空，等待人工盲审。实拍视觉判断、生产模型成本、CTR、转化率和 A/B 优胜者尚无实测数据。[对照实验与盲审步骤](docs/evaluation.md) · [离线配对记录](delivery/evaluation/summary.json)

已另行使用模拟视觉端点跑通两种架构的模型接口。每个架构使用 6 次模拟调用，包含真实 JPEG 输入、角色上下文检查、一次字幕返工与第二次成片复核。也验收了调用预算耗尽与端点失败。该结果用于说明接口和编排，实拍识别准确率及真人盲审需要独立测量。[模型接口测试记录](delivery/model-contract.json)

## 项目结构

| 位置 | 用途 |
|---|---|
| studio/planning.py、workflow.py、model.py | 候选与来源校验、SQLite 修订、三角色上下文、返工与人工确认 |
| studio/cards.py、media.py | 生成原创动画与音轨、FFmpeg 渲染和独立解码检测 |
| studio/server.py、static/ | 本地 HTTP、媒体 Range 请求、双片播放器、镜头编辑和 ZIP 导出 |
| studio/evaluate.py、scripts/、tests/ | 配对实验、盲审汇总及可重复运行的验收 |
| examples/、assets/ | 简报、商品卡、可信记录、原片与原创音乐 |
| delivery/ | 可直接查看的成片、报告、原始提案和可恢复的工作区快照 |
| runs/、uploads/、cache/ | 本机活动、上传文件及片段缓存，默认排除在 Git 之外 |

设计采用任务书对 E09b 的可编辑结果与问题定位、E03 的 Writer–Reviewer–Repair 分工的描述。A/B 首例固定其余创意元素，仅变化开场画面，参照 Google Ads 的单创意变量实验设计。[Google Ads 视频实验指南](https://support.google.com/google-ads/answer/10436762?hl=en)
