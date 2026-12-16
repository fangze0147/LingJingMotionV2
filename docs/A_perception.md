# A 感知模块

感知模块将单摄像头画面转换为公共 v0.2 `HandState`，供交互模块消费。处理链路为：取帧 → 水平镜像 → 手势分类与单手关键点检测 → 几何特征 → 位置平滑、速度与基础姿态 → 非阻塞输入接口。

## 功能状态

| 功能 | 实现情况 |
| --- | --- |
| 摄像头与关键点 | 单手 21 点检测、Closed_Fist/Open_Palm 等模型分类、镜像预览、错误传播 |
| 几何特征 | 食指指尖、掌心、两指中点、捏合比与可用张开程度 |
| 时序处理 | 预测式跳点抑制、时间自适应平滑、速度估计、姿态滞回、短暂丢帧保持与间隔过长后的历史重置 |
| 输入接口 | 后台采集、单消费者最新样本槽、资源关闭 |
| 数据工具 | 原始与处理后成对录制、定时回放、采样清单、同源对比图表 |
| 模块联调 | 摄像头或回放 → C 自由控光 → B 粒子渲染 |

姿态阈值采用默认配置，跨人标定与独立真人数据集尚未完成。轨迹分段、持续姿态确认、施法识别、冷却和交互状态机由 C 负责。素材及目标点格式由 B 维护，蒙版和采样处理复用 `demos.convert_particle_target`。

## 运行环境与入口

使用 Python 3.11，在仓库根目录执行：

```powershell
python -m pip install -r requirements-perception.txt
python -m demos.camera_landmarks
```

模型文件配置见 [A 模型配置](A_model_setup.md)。图形联调需另安装 `requirements-rendering.txt`：

```powershell
python -m demos.hand_particles
```

`camera_landmarks` 支持 `--camera`、`--backend`、`--config`、`--print-state`、`--record` 和 `--replay`；`--check` 仅加载模型并推理全黑图。PyCharm 可直接运行 `demos/camera_landmarks.py`。预览中的青色标记为平滑食指指尖，橙色轨迹为原始食指指尖，Q、Esc 或关闭窗口退出。

`hand_particles` 提供自由控光，Space 暂停、C 清屏、Esc 退出。暂停与陈旧输入处理由该演示入口管理；完整施法识别、正式按键入口及播放状态衔接尚未接入当前控制器。

## 坐标与几何特征

实现位于 `perception/features.py`。输入为已镜像的 21 个归一化二维点，左上角为原点，x 向右、y 向下。摄像头画面仅在检测前水平镜像一次。默认采集尺寸为 640×360，逻辑画布为 1280×720，两者独立配置。

实时链路调用 tracking_state_from_points：只要求第 8 点为有限二维坐标，裁剪到 0～1；掌心由 0、5、9、13、17 均值计算，缺少可用掌心时可继续使用食指。模型未检测到手或第 8 点不可用时输出无效输入。不会因拇指距离、其他手指路径长度或掌宽门限而丢弃食指。

| 字段 | 实时来源 |
| --- | --- |
| position | 食指尖 8，经过平滑 |
| palm_position | 可选的掌心均值，独立平滑，握拳时使用 |
| gesture / gesture_score | Gesture Recognizer 模型类别与置信度 |
| pinch_position / pinch_ratio | 关键点 4、8 中点及两指距离/掌宽，供 SPELL 使用；几何不可用时为 None |
| openness | 四指伸直程度的均值；完整几何不可用时为 None |
| gather_ratio | 实时源为 None，不用于握拳聚拢 |

`hand_quality(points, canvas)` 给出三项现场事实，不进入 `HandState`：掌宽（按未裁剪的 5、17 点计算）、是否有任一关键点越出画面、8 号点本身是否越界。处理器用它们判断本帧几何是否仍在可信范围内：手有一部分在画面外时停用掌心相对重建，因为此时坐标已被裁剪到画面内，掌心会饱和在边框上，相对偏移不再可比。摄像头画面没有任何越界门控时，模型对画面外关键点的估计会明显变差，而输出看不出这一点。

两指距离与掌宽均按 `sqrt(dx² + (dy×H/W)²)` 计算，先计算几何再裁剪输出坐标；掌宽取关键点 5、17 的距离。两指中点独立平滑，不随食指跳点抑制复用旧坐标。张开程度取食指、中指、无名指、小指各自“根部到指尖直线距离 / 三段骨节长度之和”，将该比值按 `clip((比值-0.5)/0.5, 0, 1)` 映射后求均值。局部几何缺失不会使仍可追踪的食指失效。

## 平滑、速度与姿态

实现位于 `perception/processing.py`，配置见 `config/perception.json`，通过 `PerceptionConfig.load(path)` 加载。省略配置文件时使用类默认值。

- 食指指尖和掌心分别平滑：`alpha = 1-exp(-dt/tau)`，`output = previous + alpha × (raw-previous)`；掌心默认 `tau=0.045 s`；食指按移动速度缩短 tau，最小为 0.015 秒，减少快速移动时的滞后。
- 原始位置距上次输出不超过 `0.0015` 画布宽度时保持原位置。死区可设为 0；过大的死区会抑制细小动作。
- 速度由相邻平滑食指指尖差分除以真实 dt 得到，y 分量乘 H/W，单位为画布宽度/秒。向量模长超过 4 时等比例缩放，`speed` 等于最终向量模长。
- `dt < 0.001 s` 时输出零速度；无效样本不再清空历史：短于 `reset_gap_s`（默认 0.3 秒）的检测中断保留位置、速度、姿态与密集区采样，恢复首帧照常受跳点门限约束；间隔达到 `reset_gap_s` 才重置，恢复首帧速度为零。输入时间戳必须严格递增。
- 捏合比≤pinch_enter（默认 0.25）进入 PINCH，已捏合时以 pinch_exit（默认 0.35）保持滞回；PINCH 优先于模型姿态。未捏合时，置信度≥0.55 的 Closed_Fist/Open_Palm 映射为 FIST/OPEN_HAND；没有模型类别时可用 openness 作几何张掌回退，其余为 OTHER，无效输入为 UNKNOWN。gesture/gesture_score 独立保留，FREE 聚拢不读取 PINCH。

几何转换函数本身返回原始特征，速度为零、姿态为 `UNKNOWN`；正式 `CameraSource.read()` 返回经过 `HandProcessor` 的结果。姿态滞回不等于持续时间确认，后者由 C 处理。

## 公共接口接入

公共字段和协议见 [接口约定](interfaces.md)。C 消费 `HandState`，B 消费 C 生成的 `EffectCommand`，不直接依赖摄像头对象。

以下是嵌入窗口循环的最小调用片段，`running` 和 `renderer` 由主程序管理：

```python
from pathlib import Path
from perception.camera import CameraSource
from perception.processing import PerceptionConfig
from interaction.controller import InteractionController

source = CameraSource(config=PerceptionConfig.load(Path("config/perception.json")))
controller = InteractionController()
try:
    while running:
        # 每轮仍需处理窗口事件、渲染和循环节拍。
        hand = source.read()
        if hand is not None:
            renderer.apply(controller.update(hand))
finally:
    source.close()
```

完整可运行示例见 `demos/hand_particles.py`。当前控制器尚未实现公共协议中的完整 `tick`、`handle_action`；接入代码不能直接调用未实现的方法。

| 返回或异常 | 含义 |
| --- | --- |
| `None` | 暂无新样本，包括设备初始化期间；窗口循环继续运行 |
| `HandState(valid=False)` | 已取得新帧，但没有可靠手部几何数据；必须传递给 C |
| 有效 `HandState` | 已镜像、平滑并带速度和基础姿态的输入 |
| `RuntimeError` | 初始化、采集、后台处理失败或已关闭；由主程序处理并清理资源 |
| `EOFError` | 仅回放源使用，表示记录已读完 |

`timestamp` 是 OpenCV 成功读帧后的单调时钟秒数，不是曝光时间或消费时间。连续帧取得相同时间戳时丢弃重复时刻的帧；模型内部的毫秒序号另行保证递增，不改变公共时间戳。

工作线程独占设备和模型，最新样本槽容量为 1，未消费旧样本会被覆盖；短暂姿态可能未被消费端观察到。`read()` 不等待新帧。调试接口 `read_sample()` 返回同帧图像、关键点、原始与处理后状态及耗时；它和 `read()` 消费同一个槽，不能混用或交给多个消费者。

正常 `close()` 可重复调用，默认等待工作线程最多 5 秒。底层驱动阻塞时会报告关闭超时，设备需待底层调用返回后才能释放；后台异常及清理错误继续向调用方传播。

## 录制与回放

```powershell
python -m demos.camera_landmarks --record data/recordings/P1_tuning_circle_1.jsonl --participant P1 --label circle --split tuning
python -m demos.camera_landmarks --replay data/tracked_samples/a_synthetic.jsonl
python -m demos.hand_particles --replay data/tracked_samples/a_synthetic.jsonl
```

采集线程在发布最新样本前保存处理后的 JSONL 与同名 `.raw.jsonl`，包含无效样本；不保存摄像头图像。两路均记录相对时间，首样本为 0，元信息包含处理配置及实际采集尺寸。`label` 是数据标注，不是识别输出。既有文件拒绝覆盖，写入错误向上传播。格式见 [数据说明](../data/README.md)。

`ReplaySource(path)` 将记录的相对时间映射到当前单调时钟，不重复镜像或平滑。未到下一样本时返回 `None`，每次读取最多交付一个到期样本，全部读完后抛出 `EOFError`。回放保留无效记录，消费滞后时不会跳帧追赶。新会话应重建输入源并重置控制与渲染状态；画布使用 `source.canvas` 中的记录尺寸。

仓库内 `a_synthetic.jsonl` 是标注 `synthetic=true` 的链路测试数据。真人录制默认位于被忽略的 `data/recordings/`。

## 数据工具与自动测试

```powershell
python -m demos.perception_data manifest data/recordings/team_manifest.csv
python -m demos.perception_data compare data/recordings/P1_tuning_circle_1.jsonl data/recordings/P1_tuning_circle_1.raw.jsonl --output outputs/P1-comparison
python -m unittest discover -s tests -v
```

清单工具生成 150 个采样条目：三人、四类轨迹的 60 条调参输入、60 条独立验证输入，以及 30 条无效输入；初始完成标记均为 NO。生成清单不代表数据集已采集。

对比工具输出位置与速度图、CSV 和统计 JSON。全程位置标准差包含主动运动，不能直接当作静止抖动误差。自动测试覆盖几何、平滑、速度、姿态、跳点确认、短暂丢帧保持、画面越界门控、密集区域重建、录制校验、回放时序、缓存和资源关闭。性能测量条件及结果见 [A 性能报告](A_performance.md)。

## 握拳聚拢与过渡

默认使用 Gesture Recognizer。自由控光保留食指移动和速度拖尾；只有模型给出 Closed_Fist 且置信度至少 0.55 才开始聚拢确认，不以两指距离、五指距离或静止速度作为门限。

连续握拳证据的前 0.12 秒，目标吸引力由 0 逐渐升至不超过 0.35；确认后目标强度固定为 1。渲染端以 0.18 秒时间常数平滑，形成逐渐汇入的过渡。模型尚未识别到握拳时继续普通拖尾，不把分类置信度解释成闭合程度。

确认后遇到可信的 Open_Palm、Pointing_Up 等非握拳姿态，持续 0.10 秒退出；None 或低置信度最多保留 0.30 秒，避免瞬时分类抖动。丢手、旧数据缺少分类、暂停或会话重置清除确认状态。

HandState.position 始终是平滑食指尖。C 的 EffectCommand.position 在握拳过渡期间平滑转到 palm_position，释放后转回食指；正常拖尾不叠加第二次位置平滑。握拳中不依赖被遮挡的食指尖作中心。

完整聚拢保持 1280 宽画布下约 100～140 像素的外围发射区域，粒子向中心汇入；范围不取决于握拳置信度或五指间距。聚拢时压低中心残影的亮度，普通移动保留连续亮轨迹。

hand_particles 显示 TRAIL、GATHER WAIT、GATHER，以及模型类别、置信度和速度。camera_landmarks 同时显示模型结果与几何姿态。分类可能受视角、遮挡和光照影响，默认置信度和时序参数仍需实际设备验证。

旧录制文件缺少 gesture 时不启用握拳聚拢；旧 position 的语义保持原值。已有性能报告对应之前的关键点模型与渲染参数，不能直接视为当前模型的性能结论。

## 张掌释放

已确认握拳后，可信 Open_Palm 持续 0.10 秒触发一次释放。C 输出 dispersion 包络，B 对现有粒子施加一次向外速度，不重新生成一团粒子。普通张掌、两指接近、其他分类或丢手不会触发释放动画。

释放中心在原聚拢位置停留约 0.20 秒，然后用 smoothstep 在 0.50 秒内返回当前食指位置。释放期间先停止新拖尾发射，随后渐进恢复；已有散开粒子继续运动、淡出。完整交接约 0.70 秒。再次确认握拳会中断返回并进入聚拢；丢手和暂停停止输入。

hand_particles 的 RELEASE 表示这段过渡。CameraSource 同时提供 SPELL 所需的 PINCH 与 pinch_position；C 负责持续捏合确认、追加中点轨迹及松开结束。hand_particles 是自由控光演示，正式模式切换由 C 的程序入口管理。

## 跳点抑制与轨迹显示

是否跳变按"与预测位置的差"判断，而不是按相邻帧位移判断：处理器用最近一次接受样本的位置与速度外推本帧的预期位置，差值超过门限才算不可信。门限为 `max(spike_jump, spike_palm_ratio×掌宽, spike_speed×min(dt, spike_dt_cap_s))`，默认 0.04 画布宽度与 0.5 掌宽。掌宽项让同一判断在手离镜头远近不同时保持同样的物理含义；`spike_dt_cap_s` 防止长时间间隔把速度项放大到失去意义。预测可减少匀速运动被误判为跳点的情况，但加减速、转向和估计误差仍可能触发门限——早期按相邻帧位移判断时，2.5 画布宽度/秒以上的正常划动每帧都会触发抑制，形成"冻结一帧、跳两步"的锯齿。

被判为不可信的采样不立即接受：需要连续 `spike_confirm_frames`（默认 3）个内部一致的候选点才确认，前两帧保持原轨迹。超过门限的短时异常会先被暂缓接受；持续更久的错误在确认窗口后接受，该规则无法区分"长时间的错误估计"和"真实的持续移动"。

被抑制的帧不冻结：沿已建立的速度继续外推，`hold_frames`（默认 3）帧内按 1、2/3、1/3 衰减到停止；候选点与运动方向相悖时（折返、急转角）停止外推，避免越过转角。外推时同步输出对应速度；停止外推时速度仍为零。密集区域内若尚未建立有效运动速度，不使用被拒绝候选点推算运动，以免静止手指被异常采样带走。`spike_jump=0` 关闭整个检查。

整只手在一帧内移动超过 `teleport_palm_ratio`（默认 1.5）倍掌宽/帧、且指尖同样不可信时，判为换手或检测框错位：本帧输出无效输入以断开下游轨迹（`Track break: re-acquiring`），下一有效帧重新建立位置，初始速度为零。该判断比较原始掌心而非平滑输出，避免被抑制期间保持的掌心自身被误判成大跳。

预览橙色实心点及橙线为模型 8 号点的原始坐标，青色圆环及线为处理后控制坐标。轨迹保留最近 0.45 秒并随时间变淡。状态行区分 `Tip tracking`、`Tip jump held: extrapolating`、`Dense region: stabilized`、`Hand partly outside: offsets gated` 与 `Track break: re-acquiring`。握拳遮挡时模型仍可能持续估计错误，过滤不能恢复图像中不可见的真实位置。

食指尖到其他手指或手腕关节点的最近距离小于掌宽的 0.22 时，启用密集区域稳定处理；退出该范围后保留 0.15 秒，避免频繁切换。这是几何歧义提示，不是模型置信度，也不触发手势。

密集区域内对时间窗 `crowd_window_s`（默认 0.12 秒）内至少 2 个采样的食指相对掌心偏移取中值，再加回当前掌心位置，以降低短时错误峰值并保留整手移动。要求至少 2 个（而不是恰好 3 个）采样：早期版本在低于约 20 Hz 的输入率下窗口内凑不满 3 个，该处理会静默失效。跳点判断与位置接受均使用重建后的坐标，避免两者依据不同信号。位置平滑时间常数至少为 0.08 秒，连续候选点确认后的追赶阶段也遵守此下限，不再因局部大位移而加速跟随；非密集区域恢复普通自适应平滑。画面内有任一关键点越界时不启用该重建。代价是密集区域内的细微指尖动作会增加延迟，持续错误坐标仍无法据此恢复。
