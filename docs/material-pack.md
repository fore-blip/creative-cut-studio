# 用自己的实拍素材替换测试卡

从 [实拍包模板](../examples/real-footage/manifest.template.json) 创建 manifest，把原片与音频放入仓库的 `assets/real-footage/`。模板的权利依据、SKU、日期、动作区间及 ROI 留空供人工确认。填写格式可参照 [完整测试卡清单](../examples/demo-pack.json)。也可以在工作台的导入窗口选取本机媒体，浏览器将上传到本地服务，由服务分配独立文件路径。每次创建新的活动会保留旧活动的磁盘记录。当前工作流针对固定的 15 秒支架收纳实验，脚本预设四个时间段。

| 字段 | 由谁提供 | 内容和单位 |
|---|---|---|
| brief | 活动运营 | 标题、受众、标准款 SKU、允许的事实 ID、起止日期、唯一测试变量 |
| product | 品牌商品资料负责人 | 型号、商品名、事实 ID → 准许的字幕原文、资料来源 |
| assets | 素材员 / 权利人 | 唯一 ID、相对路径、SKU 与依据、许可用途、许可依据、有效期 |
| shots | 剪辑师/素材员 | 动作类型、可见动作、源片起止帧、动作区域、可选裁切区域 |
| subtitles | 编导 | 各段字幕和对应事实 ID，可指定画布上的 box |
| audio | 音频权利人 | 本地文件、使用许可及有效期，至少 15 秒 |

时间码从 0 开始，区间含起点、不含终点。选择素材时先统一成 30 fps 恒定帧率，再录入时间码。坐标用左上角原点的整数像素。源素材的 `roi` 是动作区域；`crop` 是允许从全景提取特写的原片区域；`framing_crop` 可为其他镜头指定竖屏裁切。裁切必须覆盖动作 ROI、获得 `crop` 授权、保持 9:16 且至少保留 1080×1920 像素。字幕 `box` 位于**成片** 1080×1920 坐标系。三者格式均为 `[x,y,width,height]`。

首版镜头类型及最短长度为 open-wide 90 帧、open-macro 90 帧、fold 120 帧、bag 150 帧、end 90 帧。素材库没有同款特写时，open-wide 上有证据的 crop 可作为备选。去掉样例标准款全景的 crop 即可复现补拍分支。活动记录的日期须处于有效期内，素材授权须覆盖整个活动期。

```sh
python -m studio import-pack examples/your-pack.json
python -m studio import-pack examples/your-pack.json --mode model
```

模型模式会把源视频抽帧、成片抽帧、裁切证据和相应资料发送到所配置的视觉模型端点。导入前确认许可用途覆盖该端点。规则模式使用本机 FFmpeg 与已有镜头标注。型号、授权和商品事实都需要可信资料。请勿把模型对外观的猜测填入授权或型号字段。视频若被替换，应使用新素材记录或明确更新当前活动，复核来源后再确认送审。

## 给当前活动补镜

从工作台的素材库更新镜头记录，或调用 Python API。传入完整的替换记录；相同 ID 表示修改已有记录，不同 ID 表示增加候选。单纯另开活动应使用 import-pack。

```python
from pathlib import Path
from studio.workflow import Workspace

ws = Workspace(Path.cwd())
state = ws.state()
# shot_records 来自已核对、与本次授权对应的素材记录列表。
ws.action("update_assets", {
    "base_revision": state["current"], "request_id": "pickup-round-1",
    "assets": shot_records,
})
```

若撤回或替换影响已经锁定的素材，审片需由剪辑师明确处理。缓存按源文件字节与渲染参数区分新旧片段。
