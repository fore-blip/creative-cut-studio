# 单 Agent 与三 Agent 怎么比较

以一份活动简报 × 一个素材包为一组配对样本。每组的两个架构使用相同的源文件、商品事实、时间码、工具、模型标识、每次输出上限及总调用上限。单 Agent 在各阶段共用上下文，三 Agent 按角色隔离。候选校验、渲染器、缓存和成片检查相同。运行会记录简报与原片的 SHA-256、输入与输出 token、实际调用次数和耗时。相同调用上限不保证相同 token 消耗，应同时核对实际用量。缓存命中和机器负载会影响耗时。

## 离线练习

在仓库根目录运行以下命令。先启动工作台或执行 demo，以确保原创测试卡已就绪。

```sh
python -m studio.evaluate run examples/demo-pack.json --out runs/eval-offline
python -m studio.evaluate score runs/eval-offline
```

## 实拍盲审

1. 准备拥有相应授权、未参加调试的实拍素材。为每个简报制作独立 manifest，人工核对动作、SKU、授权及来源记录。
2. 设置 README 中的视觉模型环境变量。两个架构在同一进程读取同一组设置。模型价格从操作者配置读取，缺少价格时成本为 null。
3. 对同一批简报运行配对实验。系统随机执行架构顺序，为每条**首个实际渲染版本**生成随机编号，保留失败运行。
4. 只将输出的 `blind/` 发给剪辑师。每个编号含 MP4 及无架构标签的简报、商品卡、时间线与来源记录。剪辑师填 `ratings.csv` 的首次送审是否通过（1/0），用计时器记录达到可交付状态所需的实际修改分钟。空白为未测，0 分钟表示实际不需要修改。
5. 协调人保存 `coordinator.json` 与原始工作区，收回盲审表后再执行 score。汇总按架构统计首次通过数、送审数、已评分数、修改分钟、成本与首版错用型号/无依据字幕数。未能产出任何成片的运行单列，无法作首版剪辑错误计数。共享镜头或字幕按 ID 去重。
6. 在相同总预算下比较结果时检查单组实际调用、token 与停机原因。盲审未完成时留空，运行秒数不能代替人工修改分钟。

```sh
python -m studio.evaluate run examples/heldout-01.json examples/heldout-02.json \
  --mode model --corpus held-out-footage --out runs/blind-round-01
python -m studio.evaluate score runs/blind-round-01
```

本仓库的演示数据是程序生成的原创动画。实拍盲审需要独立素材、可访问的视觉模型端点和真实剪辑师。本地工作台不采集投放数据。CTR、转化率及版本优劣只能在负责人实际开展投放实验后统计。
