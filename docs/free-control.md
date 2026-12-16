# 自由控光与握拳聚拢

输入为 HandState，输出为 FREE_LIGHT/UPDATE。实现见 `interaction/free_control.py`、`interaction/gather_confirmation.py` 和 `interaction/controller.py`。

## 位置和速度

map_free_light 为纯函数：position 使用食指尖，speed 按 speed_reference=1.0 画布宽度/秒归一化，经过 smoothstep(u)=3u²−2u³ 生成 intensity。无效输入输出 position=None、intensity=0、attraction=0。它不根据距离触发聚拢。

自由控光已移除 pinch_closed/pinch_open 参数，不计算两指距离或五指距离。A 实时源仍计算两指 PINCH 和中点供 SPELL 轨迹录制；FREE 不消费这些字段来判断聚拢。

## 水平位置与色相

有效采样的 FREE_LIGHT 命令使用 `hue = hand.position[0]`，即 A 已平滑的食指尖横坐标。手从画布左侧移动到右侧，颜色经过红、黄、绿、青、蓝、紫，再回到红色；HSV 的 0 与 1 表示相同色相。

速度继续独立控制 intensity，模型握拳控制 attraction。聚拢中心转向掌心、释放中心返回食指时，命令保留上述色相值，由 B 的现有 HSV 渲染处理颜色。已有粒子保留出生时的颜色，因此移动中会留下不同颜色的拖尾。无效输入仍停止新发射；BURST 和 SPELL 的一次性效果继续使用各自默认配色。

## 姿态确认

GatherConfirmation 使用模型 gesture 和 gesture_score：

- Closed_Fist 且分数≥0.55 开始候选确认；前 0.12 秒逐渐给出 0～0.35 的预备吸引力，确认后固定为 1。
- 确认后，可信非握拳类别持续 0.10 秒退出。
- None/低置信度持续不超过 0.30 秒时保留已确认状态；超过后退出。
- 无效输入、缺少模型类别、采样间隔≥0.3 秒、暂停或重置清除状态。

分类分数不是闭合百分比。识别到握拳之前不会依据手指距离预判；不要求五指尖全部可见或手停止移动，但模型自身仍可能受遮挡影响。

## 控制与渲染

Controller 对重复、过期时间戳不重复处理。FREE 且未暂停时先生成位置与速度指令，再应用姿态确认。普通移动中心为食指尖；聚拢时中心平滑转到 palm_position（缺失时回退到 position）。过渡权重以 0.06 秒时间常数平滑，不改变 HandState.position 的含义。

渲染端将吸引力以 0.18 秒时间常数平滑。完整聚拢使用固定的外围汇入效果；普通拖尾、中心残影与聚拢粒子的亮度分别处理。具体逻辑见 `rendering/pygame_renderer.py`。

SPELL 使用 StablePoseDebouncer 和 TrajectoryRecorder；完整轨迹在下一次未暂停的 tick 中识别，成功后输出 START 并进入播放流程。Controller 的 handle_action、播放反馈、超时与冷却已实现，稳定张掌也可触发 B 已登记的 BURST；main.main 已提供正式窗口的模式切换和按键接线。A 实时源在几何可用时提供两指 PINCH 和捏合中点，C 负责稳定确认、轨迹记录和松开结束；真人摄像头表现与识别阈值仍需实机验证。

清屏、暂停切换、模式切换和输入过期会同时清除握拳确认、聚拢中心过渡及释放包络；恢复后使用新采样重新确认，避免沿用中断前的握拳状态。

## 自动检查

```powershell
python -m demos.free_control
python -m unittest discover -s tests -v
```

模拟演示不证明真实手势识别率。测试覆盖速度映射、低置信度、候选确认、短暂不确定、释放、丢手、暂停、旧记录兼容及中心过渡。

C01 的 mock_pipeline 与接口测试已迁移到当前 InteractionController，旧 DemoController 已移除。mock_pipeline 使用合成连续张掌输入触发 BURST，演示反馈与暂停；整个测试集可通过 `python -m unittest discover -s tests -v` 运行。

[StablePoseDebouncer](../interaction/pose_confirmation.py) 负责 FREE 和 SPELL 的姿态确认。Controller 用 `pose_transition` 保存本次确认的变化。FREE 稳定张掌可启动 B 登记的 BURST。SPELL 使用捏合/松开控制录制，完整轨迹在下一次未暂停的 tick 识别并转换成指令。每轮主循环调用 tick 处理无新采样、播放反馈和冷却。暂停冻结播放计时，清屏和模式切换会清理相关状态。真实输入标定及窗口仍待接入。

## Closed_Fist 到 Open_Palm 的释放

仅已确认握拳再确认 Open_Palm 才触发 dispersion。包络由 1 在 0.70 秒内降至 0；起始中心取上一条控制指令的位置，前 0.20 秒保持，随后 0.50 秒平滑返回食指。渲染器在 dispersion 从零转正时，对现有粒子施加一次向外速度，重复 UPDATE 不重复加速。释放期间取消吸引，逐步恢复普通拖尾。
