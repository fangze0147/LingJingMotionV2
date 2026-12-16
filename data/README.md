# 录制与回放格式 v0.2

采用 JSONL，一行元信息，之后每行一个样本。数组表示坐标/速度；null 对应 None；pose 使用枚举字符串。录制器与回放器已由 A 在 perception/recording.py 实现，采集命令见 docs/A_perception.md。

```json
{"type":"metadata","schema_version":"0.2","canvas_width":1280,"canvas_height":720,"mirrored":true,"participant":"P1","label":"circle","split":"tuning","synthetic":false}
{"type":"hand_state","timestamp":0.0,"valid":false,"hand_id":0,"position":null,"pinch_position":null,"velocity":[0.0,0.0],"speed":0.0,"pinch_ratio":null,"openness":null,"pose":"UNKNOWN"}
```

timestamp 使用相对首帧的秒数，保存实际间隔和无效帧。回放映射到本次单调时钟起点，按时间间隔播放；开始时重置控制与渲染状态。单元测试可采用虚拟时间，不依赖真实等待。

回放 `read()` 在下一条样本尚未到期时返回 None，只有最后一个到期样本已经交付后才抛 EOFError。None 表示一次轮询暂无新数据，不保存为虚构 HandState。记录中的无效帧必须保留，不能删除后把两段捏合误认为连续。

读入 JSON 时去掉 type 字段，将 position/pinch_position/velocity 数组转为 tuple，pose 字符串转为 Pose，然后构造 HandState。有效帧必须提供 position；pinch_position、pinch_ratio 和 openness 在对应几何可用时由实时源计算，不可用时为 null。无效帧须清空位置和几何字段并输出零速度。非有限值、非递增时间、错误版本和不一致元信息均须明确报错，不能静默读取。

v0.1 文件的字段含义与本版相同，但不能只把 schema_version 改成 0.2：需检查全部字段、坐标、速度模长和时间顺序，通过转换与校验后另存新文件，保留原始数据。尚未实现该转换工具。镜像后的记录标记 mirrored=true，回放不得二次镜像。

split 取 tuning、validation 或 invalid；label 取 circle、lightning、spiral、s 或 unknown。采集条件、是否完整等补充在元信息中。不要把调参样本复制成验证样本。真实录制放 recordings（默认忽略），经团队确认的小样例可另放 tracked_samples 并明确是否为模拟数据。

摄像头新录制元信息包含 `position_reference="index_tip_8"`，表示 position 与 velocity 使用食指指尖。旧文件缺少此标记时不可据此认定为指尖数据；回放保留原值，不做掌心到指尖的推算。

HandState 增加可选 gather_ratio（五指尖最大间距/掌宽）；新录制保存此字段，旧录制缺失时读取为 None，此字段不再控制聚拢。旧版严格字段读取器需要同步升级。

可选字段 palm_position、gesture、gesture_score 分别记录平滑掌心、模型类别和置信度，旧文件缺省为 None、None、0。Pose 支持 FIST。缺少模型类别的旧记录只回放普通控光，不推断握拳。

## 代码生成的轨迹模板

[templates/builtin.json](templates/builtin.json) 已保存圆、闪电、外向内螺旋与 S 形各一个基础模板，来源为 synthetic。模板格式、生成命令、绘制方向和 Python 加载方法见 [模板说明](templates/README.md)。原始坐标保存在文件中，加载时用现有预处理转换为 64 点；这些样本不计作真实手势验证数据。
