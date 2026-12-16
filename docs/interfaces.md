# C01 共享接口约定 v0.2

状态：C 提交的可执行评审稿，尚未取得 A、B 的评审确认。类型与方法签名见 `common/contracts.py`，行为以本文约定为准；修改时必须同步二者。评审记录见 [C01 交付与评审表](c01-review.md)。本文规定接入方式，不表示摄像头、识别算法、粒子画面和截图已经完成。

编写主程序时，可先查看 `common/contracts.py` 中各公共数据类、协议类及方法的中文文档字符串，了解调用时机、参数含义、返回值和结果应交给谁；完整主循环顺序见本文第 9 节。Protocol 是接口声明，主程序实际创建和调用各模块的具体实现对象。

## 1. 范围与责任

保留三个模块协议：`PerceptionSource`、`Controller`、`Renderer`。模块通过数据对象通信，不互相访问摄像头、模型或粒子内部数组。

| 接口或工作 | 输出方 | 接收方 / 接入责任 |
| --- | --- | --- |
| `HandState`、`PerceptionSource` | A：采集、镜像、平滑、姿态和回放 | C：只消费新采样 |
| `EffectCommand`、`Controller` | C：模式、稳定确认、状态机和轨迹识别 | B：执行效果，不重新判断手势 |
| `EffectSpec`、`RenderEvent`、`RenderStats` | B：能力清单、播放反馈、渲染统计 | C：检查支持情况、推进状态、展示信息 |
| `UserAction`、`HudState` | C：按键映射、主循环、HUD 内容与布局 | B：提供绘图接入点，最后绘制 HUD |
| PNG 截图 | B：保存完成绘制的画面 | C：处理 S 键、路径、元信息与成功/失败提示 |
| 共享画布、时钟、会话重置 | 三人共同 | C 的程序入口统一协调 |

`common` 只使用标准库，不依赖 OpenCV、MediaPipe 或 Pygame。公共数据类不可变；位置和轨迹使用元组，避免下游悄悄修改上游数据。

## 2. 坐标、时间与数值

- 本期单人单手，`hand_id=0`，不表示已实现跨帧身份追踪。
- 共用 `CanvasSpec(width=1280, height=720)`；这是默认逻辑画布，正式入口可统一配置。改变宽高比时须同步 A、B 并重置 A 的滤波与速度历史。
- A 负责镜像一次。输出与镜像后的预览一致，C、B 不再镜像。回放元信息 `mirrored=true` 也不得再次镜像。
- 左上角为 `(0,0)`，x 向右、y 向下。位置按宽、高分别归一化到 `[0,1]`。B 在绘图时换算像素；整数像素索引应限制在 `0..W-1`、`0..H-1`。
- A 在输出前限制越界位置，无法可靠计算的样本输出 `valid=False`，禁止向下游发送 NaN/Inf。坐标裁剪和滤波的先后顺序由 A 固定并记录，不能逐帧切换。
- `timestamp` 为采集时刻的单调时钟秒，不使用系统日期时间；同一会话严格递增。C 的 `tick(now, ...)` 使用同一时钟，`now` 不早于本轮样本的采集时刻，且不可倒退。
- 录制文件使用相对时间；回放映射到本次单调时钟起点。测试可以采用同一套虚拟时钟。
- C 忽略重复或过期样本。无新采样时不伪造时间戳；渲染频率与采样频率分开。
- 数值字段必须有限。`HandState`、`EffectCommand` 等边界数据类会校验范围和组合，违规抛 `ValueError`，不静默“修正”错误接口数据。

## 3. A → C：采样与姿态

### 3.1 HandState

| 字段 | 类型 / 单位 / 约定 |
| --- | --- |
| `timestamp` | 有限数值，单调时间秒 |
| `valid` | `bool`；本帧是否有可用的手部数据 |
| `hand_id` | 整数，固定 0 |
| `position` | 平滑后的食指指尖 `(x,y)`；食指指尖为关键点 8 |
| `pinch_position` | 平滑后的关键点 4、8 中点，供 SPELL 轨迹采样；几何可用时即使未捏合也输出 |
| `velocity` | 食指指尖 `(vx,vy)`，两个分量均为“画布宽度/秒”，允许负数且不限制到 1 |
| `speed` | `hypot(vx,vy)`，非负，不限制到 1；运行时比较容差为 `1e-6` |
| `pinch_ratio` | 拇指尖 4 到食指尖 8 的距离 / 掌宽，掌宽取 5 到 17 的距离；非负，可大于 1 |
| `palm_position` | 可选，平滑后的 0、5、9、13、17 均值；C 握拳时使用此中心 |
| `gesture` / `gesture_score` | 可选模型类别及 0～1 置信度；旧记录默认为 None/0 |
| `gather_ratio` | 五指尖 4、8、12、16、20 两两距离的最大值 / 掌宽；非负，可大于 1；保留为几何诊断，不触发聚拢 |
| `openness` | `[0,1]` 张开程度；算法和分类阈值由 A 标定 |
| `pose` | `Pose` 枚举：`UNKNOWN / PINCH / OPEN_HAND / FIST / OTHER`；PINCH 优先，其次可信模型 FIST/OPEN_HAND；无模型类别时可用几何张掌回退 |

画布宽 W、高 H；归一化食指指尖差分为 Δx、Δy，采样间隔为 Δt：

```text
vx = Δx / Δt
vy = Δy × (H / W) / Δt
speed = sqrt(vx² + vy²)
distance(a,b) = sqrt((ax-bx)² + ((ay-by) × H/W)²)
```

捏合比的两段距离都使用上述保持宽高比的距离公式。旧几何转换在掌宽接近零时返回无效样本；当前食指实时链路不依赖该比值。食指指尖与捏合中点分别维护滤波历史；速度始终来自食指指尖，不随模式切换到捏合中点。C 用捏合中点记录轨迹，做形状匹配前再按宽高比转换为同一尺度。

无手、低置信度或无法可靠计算时，统一输出：

```python
HandState(timestamp=t, valid=False)
# position/pinch_position/pinch_ratio/openness/gather_ratio = None
# pose = Pose.UNKNOWN, velocity = (0.0, 0.0), speed = 0.0
```

有效帧必须提供 position。实时源在几何可用时提供 pinch_position、pinch_ratio、openness；局部几何不可用时相应字段为 None，不能据此启动 SPELL 录制；不能只给 valid=True 而无位置。短暂丢手期间输出无效输入，A 保留内部历史；恢复时仍执行跳点检查。有效输入间隔达到 reset_gap_s（默认 0.3 秒）或发生整手轨迹断点后重新建立历史，首帧速度为零。

### 3.2 PerceptionSource

| 方法 / 结果 | 语义 |
| --- | --- |
| `read() -> HandState \| None` | 立即轮询最新样本，不等待下一摄像头帧；内部可保留容量为 1 的最新数据槽 |
| 返回有效 `HandState` | 有新采样，且检测到可用的手 |
| 返回 `HandState(valid=False)` | 有新采样，但本帧没有可用的手 |
| 返回 `None` | 暂无新采样；不是丢手事件，也不是回放结束 |
| 抛 `EOFError` | 回放最后一个到期样本已交付，后续数据耗尽；等待下一条样本到期时返回 None |
| 抛 `RuntimeError` | 设备打开失败、设备断开或无法继续采集，带可理解的错误消息 |
| `close()` | 释放设备或回放资源，可重复调用 |

仅修改返回类型不能让阻塞式摄像头读取变成非阻塞。若 A 使用阻塞读取，应在采集线程或回调内读取，`read()` 只取缓存。摄像头错误不得默默替换成模拟输入。最新帧策略可能跳过短暂姿态，因此 C 只根据实际收到的连续观测确认手势。

### 3.3 GestureEvent

保留 `pose/timestamp/hand_id` 三字段，含义是单帧姿态观测，**不是**已稳定确认的触发事件。默认只走 `Controller.update(hand)`。若未来启用独立通道，须按 `(timestamp, hand_id)` 配对，两条通道不可被当成两次输入。无效样本由 `HandState.valid` 表达。

## 4. C → B：特效指令

### 4.1 EffectCommand

| 字段 | 约定 |
| --- | --- |
| `effect_id` | `FREE_LIGHT / BURST / SHIELD / LIGHTNING / PATRONUS / DARK_MARK` |
| `phase` | `UPDATE / START / STOP / CLEAR` |
| `position` | `[0,1]` 坐标；START 必填；UPDATE 为 None 表示停止新发射，已有粒子自然衰减 |
| `intensity` | `[0,1]`，C 将食指指尖速度按可配置参考速度映射后输出；B 映射为发射量等视觉参数 |
| `radius` | 非负，半径占画布宽度的比例，B 乘 W 得像素；0 表示使用效果默认值 |
| `attraction` | 新增，`[0,1]` 聚拢程度；0 不额外聚拢，1 为配置的最大吸引强度；C 根据模型握拳分类做时间确认后输出，B 负责物理参数 |
| `dispersion` | 0～1，FREE_LIGHT 张掌释放包络；上升沿对现有粒子施加一次向外速度，重复 UPDATE 不重复触发，默认 0 |
| `hue` | 新增，`None` 用效果默认配色，否则为 HSV 色相 `[0,1]`，0 与 1 环绕相同；饱和度/明度由 B 定义 |
| `target_id` | 可选的素材或点云键；None 使用该效果登记的默认目标，没有默认目标则使用其内置造型 |
| `event_id` | START/STOP/CLEAR 必填，会话内严格递增的正整数；UPDATE 必须为 None |

当前 C 的有效 FREE_LIGHT/UPDATE 使用平滑食指尖横坐标作为 hue；聚拢及释放过渡沿用该值。无效采样的停止命令使用默认 hue=None，一次性效果保留默认配色。B 负责 HSV 到实际颜色的转换。

`intensity` 不再同时承担吸引强度或颜色的含义。演示控制器采用简单映射，仅用于验证传值；正式参考速度、握拳确认和配色策略由 C、B 联调标定。

### 4.2 指令生命周期

- `UPDATE` 是持续参数，不产生终止反馈。FREE_LIGHT 可通过 UPDATE 直接开始持续发射；有限时长效果的 UPDATE 只修改已在播放的实例，不得隐式 START；不存在实例时忽略。
- `START` 创建播放实例。每个 `effect_id` 同时最多一个 START 实例；新的合法 START 替换旧实例时，为旧 START 返回 CANCELLED，再启动新实例。
- `STOP` 立即停止指定 `effect_id` 的发射并清除其残留粒子；若有 START 实例，返回对应的 CANCELLED。目标不存在时无操作，不额外产生反馈。
- `CLEAR` 立即清除所有效果及残留粒子，不看 `effect_id`；每个尚未终止的 START 各返回一个 CANCELLED。清屏不重置编号。
- START 在登记的时长上限内结束并清除该实例，返回 FINISHED。STOP/CLEAR/START 替换与自然结束竞争时，以 B 实际处理顺序为准；同一 START 只能终止一次。
- 不可用的效果或未知 `target_id`：START 返回 FAILED，消耗该编号，但不破坏已经播放的旧实例；UPDATE 抛 ValueError，暴露调用方错误。STOP 对不存在的效果仍为无操作，CLEAR 始终全局执行。
- STOP/CLEAR 的位置、强度等外观字段不参与执行。构造指令时仍须满足数据类的类型和范围约束。

### 4.3 编号与队列

C 对 START/STOP/CLEAR 使用同一个递增计数器，不按效果分别编号。B 记录最大已处理编号；收到 `event_id <= 最大编号` 时直接忽略，不重复播放或重复反馈。

该去重方式以**可靠、按编号顺序传递**为前提，编号可以有空隙。当前同进程列表按顺序调用 `apply()` 即可；以后引入线程/队列时，必须保持顺序且不得丢弃一次性指令。UPDATE 可按同一效果合并为最新值，但不得跨过 START/STOP/CLEAR 合并或重排。

## 5. B → C：能力、反馈和统计

### 5.1 EffectSpec

`get_effect_specs() -> tuple[EffectSpec, ...]` 在启动时提供本渲染器实际支持的效果，每个 effect_id 仅出现一次。本期在会话内保持不变；更换素材清单需重启会话。

| 字段 | 约定 |
| --- | --- |
| `effect_id` | 支持的效果枚举；定义了枚举不代表已经实现 |
| `max_duration_s` | START 的最长动画时间，有限效果必须为正数；只有持续 FREE_LIGHT 可为 None |
| `target_ids` | 本效果接受的键元组，无重复；具体素材键由 B 随资源实现登记 |
| `default_target_id` | 默认键或 None；非 None 时必须出现在 target_ids |

C 只能选择登记的效果和素材。持续效果没有自然结束期限，不进入需要自动结束的施法播放流程。当前控制台模拟器只登记 FREE_LIGHT 和 BURST；BURST 的 0.6 秒是测试时长，不代表正式美术规格。

### 5.2 RenderEvent

```text
source_event_id: 原始 START 的 event_id，绝不是 STOP/CLEAR 的编号
kind: FINISHED（自然完成）/ FAILED（启动或运行失败）/ CANCELLED（被取消）
message: 可选错误或诊断文字，默认空字符串
```

`poll_events() -> list[RenderEvent]` 取走全部待处理反馈，再次调用为空，除非有新反馈。每个不重复的 START 请求最终恰好产生一次终止反馈；失败也要反馈，不能让 C 永远停留在 PLAYING。重复 START 不新增反馈。会话 reset/close 是丢弃旧反馈的例外，不能在 reset 后投递旧会话事件。

C 仅接受与当前 `active_event_id` 匹配的反馈，清屏、换模式、超时后的迟到反馈全部忽略。正常 FINISHED 进入 COOLDOWN；FAILED/CANCELLED 回到 IDLE 并清除本次施法。C 依据 `max_duration_s + playback_grace_s` 设置播放看门狗；反馈超时则发送 STOP、清除当前编号并提示失败。

### 5.3 RenderStats

`get_stats() -> RenderStats` 返回最近一次完成 `draw()` 的统计快照：

- `frame_id`：会话内绘制帧编号，从 1 开始；尚未绘制时为 0。
- `particle_count`：该帧实际存活粒子数，非负整数。
- `active_effects`：该帧仍在运行或仍有可见残留的效果，无重复。

`apply()` 或 `update()` 后、下一次 `draw()` 前，统计仍描述上一幅已完成画面。控制台没有粒子，粒子数始终为 0，不得用指令数量冒充粒子数。

## 6. C 的入口与状态规则

### 6.1 Controller 方法

| 方法 | 责任 |
| --- | --- |
| `update(hand, *, pen_geometry=None) -> list[EffectCommand]` | 仅处理新采样，识别输入状态和轨迹；旧/重复 timestamp 返回空列表 |
| `handle_action(action) -> list[EffectCommand]` | 处理 TOGGLE_MODE、CLEAR、TOGGLE_PAUSE；SAVE/EXIT 由应用入口处理，传到控制器应报 ValueError |
| `tick(now, events) -> list[EffectCommand]` | 每个主循环调用，即使 read() 为 None；处理输入陈旧、播放反馈、超时和冷却 |
| `snapshot() -> ControllerSnapshot` | 返回不可变的模式、状态、暂停标志、输入状态、轨迹和提示 |
| `reset_session()` | 恢复 FREE/IDLE/未暂停；清除样本历史、轨迹、计时和事件编号 |

`ControllerSnapshot` 字段为 `mode/state/paused/hand_valid/pose/trajectory/active_event_id/message/cursor_position/pen_down`。`trajectory` 是归一化捏合中点的元组；只读快照不能被 HUD 修改。`hand_valid` 表示最近输入是否可用且未陈旧，不表示当前允许触发手势。可选 cursor_position: Point | None 默认 None，用于 SPELL 的 HUD 光标，不属于轨迹，也不产生 EffectCommand。录制中遇到 CV 标记的异常帧，光标停留在上次可信位置。其他帧优先使用最新 pinch_position；仅 IDLE 缺少中点时回退到 position。非 SPELL、暂停、输入不可用、JUDGING/PLAYING/COOLDOWN 时返回 None。pen_down: bool 默认 False，表示当前允许轨迹采样（包含姿态误判宽限），供 B 决定绿色光标；不能仅凭原始 pose 判断是否正在采样。没有新帧时，tick 仍会使过期宽限的 pen_down 变为 False，不产生补点。

### 6.2 模式、触发与异常

- FREE：食指指尖控制位置和速度强度；模型握拳分类控制聚拢；已确认握拳后再确认张掌，通过 FREE_LIGHT.dispersion 触发释放；稳定张掌可启动 B 已登记的 BURST。
- SPELL 稳定捏合开始单笔记录，仅稳定 Pose.OPEN_HAND 才正常结束。录制中有效 OTHER/FIST 可以沿用最近一次可信 PINCH 的宽限，默认 `pose_grace_s=0.15` 秒。若同帧手形支持两指仍靠近，OTHER 可额外容忍 0.20 秒。宽限只由可信 PINCH 刷新。参数为有限非负数，设为 0 可关闭两种宽限。张掌、无效帧、UNKNOWN 或中点缺失立即暂停并清除宽限资格。到期后暂停加点，重新捏合可继续。稳定张掌后进入 JUDGING，在 tick 中消费一次完整轨迹。匹配成功且 B 支持该效果时发出 START，锚点取原始归一化轨迹包围盒中心。失败回到 IDLE 并提示。
- 摄像头的 `CameraSample.pen_geometry` 是可选的同帧 `PenGeometry`，包含以图像宽度为单位的原始掌部点、笔尖中点、尺度、二维及可选三维指距比、边界与跳点标志。越界或突跳时，A 阻止异常点进入笔尖平滑历史，C 不加点也不刷新宽限。持续不可用沿用 `lost_cancel_s`。没有几何量时沿用原 HandState 规则。该扩展不写入旧版 HandState 回放文件。见[手形辅助与转弯实验](spell-pen.md)。

当前 A 的实时跟踪源在几何可用时提供两指 PINCH、pinch_position 和 pinch_ratio；PINCH 判断优先于模型姿态，FREE 聚拢仍独立读取 gesture/gesture_score。局部几何不可用时相应字段为 None，不能据此启动录制。摄像头适配层到 C 的捏合录制与张掌结束流程已有合成输入测试，真人识别表现和阈值需继续实机标定。
- SPELL 先定位、再捏合等待确认、光标变绿后移动绘制。IDLE 等待稳定捏合时不记录坐标；确认帧才调用 recorder.start(current_pinch_position, timestamp)，不回填准备动作。定位和确认仍属于 IDLE，复用 pose_debouncer 的候选计时，无需新增公共交互状态。默认光标青色表示定位、IDLE 中 PINCH 为黄色；RECORDING 中 pen_down=True 为绿色（包含误判宽限），暂停采样时黄色。光标不留拖尾、不参与识别，只随 HUD 绘制并遵循 capture(include_hud) 的设置。
- 正常施法顺序为 `IDLE → RECORDING → JUDGING → PLAYING → COOLDOWN → IDLE`。RECORDING/JUDGING 不触发张掌爆发；PLAYING/COOLDOWN 不接受新施法。
- SPELL 只在 IDLE/RECORDING 中累计姿态候选确认。JUDGING/PLAYING/COOLDOWN 中收到的姿态仍更新输入健康状态，但清空候选计时。即使用户提前捏合，回到 IDLE 后仍须用新采样重新稳定确认，随后可开始下一笔，无需切换模式。FREE 的确认规则保持原有行为。
- 一次触发后必须先退出相应姿态，再重新稳定进入，不能持续张掌每隔一个冷却就重复触发。
- 稳定确认只基于新采样；单靠 tick 或重复帧不能确认手势。姿态变化或无效帧清除确认计时，恢复后重新确认。长于 input_stale_s 的输入间隔不能跨过去累计“稳定”时长。
- 新无效帧立刻停止 FREE_LIGHT 新发射，保留粒子的自然衰减。RECORDING 短暂丢手时暂停追加轨迹；从首个无效采样起连续达到 lost_cancel_s 则取消本次轨迹并回到 IDLE。
- 暂无新采样时，距离最后一个采样达到 input_stale_s，立即停止持续发射；若正在录制则取消轨迹并提示输入中断。无数据不能被当作“仍在捏合”继续采样；从未收到采样时保持不可用状态。
- 已启动的特效可在丢手后自然播放；不把输入丢失当成播放结束。

### 6.3 时间参数

摄像头主入口与模板采集工具共用 interaction/camera_profile.py：捏合确认后仍处于 IDLE，以 start_radius=0.008 的画布宽度单位检查起点停稳，连续 start_settle_s=0.12 秒后才进入 RECORDING。位置离开当前小范围就从新位置重新计时；中途姿态变化、丢点、陈旧输入、暂停、清屏或模式切换会重置等待。录制前的点不回填；起点停稳并不能推断“移动到起点”的主观意图，仍应先定位再捏合。Controller 的底层 start_settle_s 默认 0，可显式关闭此额外等待。

真实摄像头模板默认保存 camera.json，和 builtin.json、鼠标 custom.json 一起加载；独立测试存 outputs/camera-evaluation，不自动入库。新增模板后重建 Controller 生效，reset_session 不重新加载文件。采集工具使用 C 的真实录制结果，类别由人标注。

共享结构为 `InteractionTiming`，单位均为秒，初值仅供开始联调，不能当作已测出的最佳阈值。

| 参数 | 初值 | 用途 |
| --- | --- | --- |
| `pinch_confirm_s` | 0.2 | 捏合开始确认 |
| `open_confirm_s` | 0.2 | 张掌确认 |
| `release_confirm_s` | 0.1 | SPELL 明确张掌结束轨迹的确认 |
| `cooldown_s` | 0.8 | 一次成功播放后的冷却 |
| `lost_cancel_s` | 0.3 | 连续无效采样导致的录制取消 |
| `input_stale_s` | 0.3 | 无新采样的陈旧判定 |
| `playback_grace_s` | 0.5 | 播放反馈超时宽限 |
| `max_animation_dt_s` | 0.1 | 单次动画推进上限 |

以上为公共结构默认值。摄像头主入口 `main.main` 显式使用 release_confirm_s=0.2、lost_cancel_s=0.5。持续没有新采样仍按 input_stale_s=0.3 取消录制。轨迹识别另配置 max_match_distance=0.12、min_match_margin=0.015，比较正反绘制方向。摄像头入口默认 turn_mode=geometry，对距离接近的 S 与闪电按不同类别的最佳联合得分做差，其他情况沿用原始距离差。模糊时拒识。识别成功时 `RecognitionResult.distance` 仍是所选模板的原始形状距离。详见 [转角复核与评估](spell-accuracy.md)。这些参数尚未用独立真人样本标定。

输入确认使用采样时间；陈旧判定使用单调墙钟；冷却和播放看门狗累计未暂停的墙钟时间。B 的动画推进使用截断后的 dt，过长卡顿可能触发 C 的播放超时，这是预期恢复路径。不得把截断后的动画 dt 用于输入陈旧判定。

## 7. 键盘操作与暂停

键盘负责模式管理、恢复和调试。真正的手势识别仍来自 A 的输入。C 的窗口入口仅在新按下时派发一次 UserAction，忽略按住产生的自动重复，释放后才允许下次派发。

| 按键 | UserAction | 约定 |
| --- | --- | --- |
| Tab | TOGGLE_MODE | FREE/SPELL 切换；发送 CLEAR，取消轨迹、确认计时和当前播放；保留暂停标志 |
| C | CLEAR | 清除所有画面、轨迹和待触发状态；回到 IDLE，保留模式和暂停标志；不重置 event_id |
| Space | TOGGLE_PAUSE | 切换暂停；取消未完成轨迹和确认计时，停止持续发射；保留已有播放与冷却状态 |
| S | SAVE | 主程序请求当前完成帧截图；不生成 EffectCommand，不改变识别状态 |
| Esc / 关闭窗口 | EXIT | 主程序退出循环，在 finally 中释放输入和渲染资源 |

暂停期间仍轮询窗口、输入、反馈并绘制 HUD；B 收到 `update(0)`，C 不累计冷却/播放时长，但继续检查输入是否陈旧。恢复时须等待新输入、重新确认姿态。主循环始终更新上一轮时间，暂停/恢复切换帧的动画 dt 设为 0，避免补算暂停时间。

测试预览器可以人工触发效果，但不将其映射为普通操作快捷键，也不计入识别准确率。HUD 和保存元信息须明确标记 `manual_trigger=true`；本会话发生过人工触发即保持该标记，重新会话才清除。

## 8. HUD、绘制与保存

`draw(hud: HudState | None = None)` 先绘制效果，最后绘制 HUD；None 表示仅绘制画面。C 编写 HUD 布局，B 在渲染实现内部提供画布并调用布局函数。窗口对象不进入公共数据类。

`HudState` 包含：

- `controller`：本次绘制使用的 ControllerSnapshot。
- `fps`：主循环实际测量的绘制帧率，有限非负；未统计前为 0。
- `input_kind`：`CAMERA / REPLAY / SYNTHETIC`。
- `manual_trigger`：是否使用过人工触发。

HUD 至少显示模式、状态、暂停、输入是否有效、FPS、粒子数、当前识别提示和输入来源。粒子数由 B 使用本帧实际统计填入 HUD，不从旧统计猜测。示例控制台只打印部分字段，正式 HUD 待实现。

`capture(path: Path, include_hud=False) -> Path` 的约定：

1. 由 B 保存最近一次完成 draw 的 PNG；默认排除 HUD，B 须保留该帧的作品层。include_hud=True 保存完整显示层。
2. C 在 draw 后、下一次 apply/update 前调用，保证截图、该次 HudState.controller 和 get_stats() 属于同一帧。随后写同名 JSON 元信息，至少包括版本、frame_id、输入来源、人工触发标记、模式、状态和粒子数。
3. C 创建输出目录并选取不冲突的文件名；B 以不覆盖方式写入。目标已存在抛 FileExistsError；尚无完成帧或扩展名不是 .png 抛 ValueError；其他写入失败抛 OSError。返回保存文件的绝对路径。
4. C 提示实际成功或失败，不因按下 S 就宣称保存成功；图片与元信息分别写入，其中任一失败都须明确报告。
5. `ConsoleRenderer.capture()` 明确抛 NotImplementedError，因为没有图像；不写伪造 PNG。

## 9. 主循环、会话和关闭

启动时读取 B 的 EffectSpec，检查入口所需能力，给 C、B 配置同一 CanvasSpec。没有摄像头或缺少必要资源时明确报告；模拟输入由用户显式选择。

每轮按以下顺序执行，所有命令保持生成顺序：

1. 处理窗口事件；过滤按键重复；模式、清屏、暂停交给 handle_action；SAVE 设保存标志，EXIT 结束循环。
2. 摄像头只轮询一次 `sample = source.read_sample()`，新样本交给 `controller.update(sample.state, pen_geometry=sample.pen_geometry)`。普通输入源仍用 `source.read()` 和 `controller.update(hand)`。没有新样本就跳过 update。读取输入后再取单调时间 now。
3. 将 renderer.poll_events() 的结果交给 controller.tick(now, events)，将返回指令追加到本轮命令列表。
4. renderer.apply(commands)；按实际间隔计算动画 dt 并限制上限，暂停或切换暂停状态时使用 0；调用 renderer.update(dt)。
5. 构造 HudState 并 renderer.draw(hud)；有保存标志时再 capture 和读取 get_stats，使用刚才绘制的同一份控制快照。
6. 更新时钟基准。无新输入也重复这些步骤，窗口和超时处理不能停下来。

`update()` 或 `apply()` 产生的新渲染反馈在下一轮 poll 时接收。回放到 EOF 后，本期默认退出并关闭资源；循环回放应显式启动新会话。打开或运行设备时发生错误，由主程序显示错误并进入资源清理流程。

新会话/重开回放时：停止接入旧输入和旧反馈，清空传输队列，依次调用 C、B 的 reset_session，重置/重建 A 的输入源及滤波历史，再建立新回放时间基准。不得只把 C 的编号归零而保留 B 的去重状态。普通清屏、切换模式不启动新会话。

由创建方在 finally 中关闭输入和渲染资源，close 可重复调用。窗口关闭、异常退出、EOF 均须释放资源。

## 10. 从 v0.1 迁移

- 共享常量 `SCHEMA_VERSION` 更新为 `"0.2"`；本版加入方法和校验，属于需要同步升级的开发版接口变更。
- A：read 增加 None 分支，必须非阻塞；有效 HandState 字段补全；按规定输出无效帧和恢复零速度。JSON 的坐标数组读入后转为 tuple，pose 字符串转为 Pose，不能直接把 JSON 字典原样传给构造器。
- C：更新控制器的 handle_action/tick/snapshot/reset_session；即使没有新采样也调用 tick；把 S/Esc 留在主程序。
- B：增加 draw 的 HUD 参数、能力清单、反馈队列、统计、capture、会话重置以及一次性指令去重。
- 原有指令字段含义不变；新增 attraction 默认为 0，hue 默认为 None。生产渲染器须显式实现对应语义，不能把 intensity 同时解释成多种控制量。
- 录制文件改写版本前须检查和转换数据，禁止仅改元信息。格式详见 [录制与回放](../data/README.md)。
- 变更公共字段、单位、默认行为或方法时，先更新本文、公共类型、模拟样例和测试，再由上下游评审；不得各自在模块里维护不兼容副本。

## 11. 当前可验证边界

`demos.mock_pipeline` 已使用当前 `InteractionController`，通过合成连续张掌输入触发 BURST，并演示持续参数、按键动作入口、输入陈旧、播放反馈、模式切换和暂停。旧 DemoController 及 start_demo_effect 演示入口已移除；实际键盘事件仍由后续窗口适配层产生。

`ConsoleRenderer` 模拟编号去重、逻辑播放时长和终止反馈，支持帧统计快照，但没有真实粒子、窗口、键盘监听、HUD 图层或 PNG。正式稳定确认、轨迹匹配、真实摄像头恢复、图像保存和实际性能由后续任务实现并验证，不能以本次接口测试替代验收。

运行：

```sh
python -m unittest discover -s tests -v
python -m demos.mock_pipeline
```

位置语义：当前 position 与 velocity 使用食指指尖（8），替代原掌心定义；字段结构仍为 v0.2。摄像头新录制用 position_reference=index_tip_8 标记，旧录制保持原位置值。上下游应使用同一位置语义版本。

握拳聚拢与两指 PINCH 独立：自由控光使用 gesture/gesture_score；两指几何量继续用于轨迹录制。JSONL 读取兼容缺少新增可选字段的旧记录；包含新字段或 FIST 枚举的记录需要更新后的读取器。

自由控光的握拳聚拢由 GatherConfirmation 确认，候选期间可输出少量预备吸引力；时序见 free-control.md。HandState.position 始终是食指尖；EffectCommand.position 在聚拢时平滑转到 palm_position。

Pose 增加 FIST，用于可信 Closed_Fist 分类；模型 Open_Palm 映射为 OPEN_HAND。几何 PINCH 不触发自由控光聚拢。

实时 CameraSource 提供两指 PINCH、两指中点、捏合比及可用张开程度。PINCH 使用 pinch_enter/pinch_exit 滞回，模型类别不阻断捏合判定。FREE 只根据 gesture/gesture_score 确认聚拢，SPELL 根据 pose 与 pinch_position 录制。Closed_Fist 到 Open_Palm 的释放时序见 free-control.md。
