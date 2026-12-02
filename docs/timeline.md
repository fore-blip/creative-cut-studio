# 时间线、修订和二次开发

`timeline.json` 可以从成片旁取得。canvas 固定宽高、帧率和总帧数。variants.A 和 variants.B 为两个画面轨；subtitles 和 audio 只存一份；shared_ranges 指定 A/B 的联动范围。每个片段包含素材 ID、成片帧区间、原片帧区间、可选裁切、动作 ROI 及型号/授权依据。完整商品卡、音频及素材记录另存于 sources.json。片段 ID 稳定，便于小范围编辑。

在工作台点选时间线镜头或字幕，可以定位、锁定和修改。若用外部工具编辑时间线，建议先记录当前修订号，复制一份 JSON 后提交。以下脚本在项目根目录执行，将折合字幕放在成片下方。读取 state 得到的是已提交数据的副本。成功的修改会写新修订并重新审片。

```python
from pathlib import Path
from studio.workflow import Workspace

ws = Workspace(Path.cwd())
state = ws.state()
base = state["current"]
ws.action("repair", {
    "request_id": "edit-sub-fold-once",
    "base_revision": base,
    "operation": {"kind": "subtitle", "subtitle_id": "sub-fold",
                  "box": [225, 1450, 630, 145]},
})
```

若需逐轨修改，可将 operation 换成 `{"kind":"clip","clip_id":"open-B","asset_id":"STD-WIDE","source_in":30,"crop":[270,480,1080,1920]}`。整条时间线回读使用 `{"kind":"timeline","timeline":编辑后的对象}`，需基于当前版本提交。音频与获准事实由活动资料控制。相同 request_id 和内容重试会返回现有结果。过期的单轨编辑会检查目标是否在期间被修改，若已冲突则要求重新读取当前时间线。人工锁镜与 A/B 固定的实验控制轨分开存储。

商品卡文字发生变化时，使用 `ws.action("update_product", {"base_revision": base, "request_id": "card-v2", "product": 新商品卡})`。同一事实 ID 的字幕会追随新卡片并保留其他镜头。资料变化后需重新确认送审。重新导入 manifest 适用于一项新活动。
