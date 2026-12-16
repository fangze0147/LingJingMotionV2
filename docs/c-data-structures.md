# 成员 C 数据结构速查与存储说明

本文面向 C 的交互控制、轨迹识别、主循环、HUD 与保存工作。2026-12-01 已按当前 v0.2 公共类型、Controller、姿态防抖器、轨迹记录器、长度校验和轨迹预处理模块核对。已实现部分及后续设计分别标注。

源码：[公共类型](../common/contracts.py)、[当前控制器](../interaction/controller.py)。行为约定见 [接口文档](interfaces.md)。

状态标记：**已定义**＝类型存在；**已保存**＝当前控制器已有该变量；**待实现**＝后续模块的设计建议，名称可以调整。类型或字段存在不等于完整功能已经实现。

### Python 类型标注怎么读

下面所有表格的“类型”列说明变量可以保存什么；附录给出完整 Python 标注。`变量名: 类型` 是类型提示，不会创建该类型的对象，也不会自动实现判断逻辑。

| 写法 | 含义 | 示例值 |
| --- | --- | --- |
| int | 整数 | 7，用作事件编号 |
| float | 小数数值 | 0.2，用作秒数或强度 |
| bool | 真或假 | True、False |
| str | 字符串 | "请重新绘制" |
| None | 当前没有值 | 尚未开始录制时的开始时间 |
| Pose、Mode 等 | 限定取值的枚举类型 | Pose.PINCH、Mode.SPELL |
| HandState、EffectCommand 等 | 自定义数据对象 | 某一帧输入、某一条指令 |
| list[Point] | 可追加、可清空的坐标列表 | [(0.2, 0.3), (0.4, 0.5)] |
| deque[HandState] | 便于从队首删除的输入队列 | 按采样时间排列的 HandState 对象 |
| tuple[Point, ...] | 任意长度的只读坐标序列 | ((0.2, 0.3), (0.4, 0.5)) |
| dict[EffectId, EffectSpec] | 以效果枚举为键、能力描述为值的字典 | 通过 EffectId.SHIELD 查询能力 |
| set[str] | 不重复的字符串集合 | {"space", "tab"}，表示已按下的键 |
| Path | pathlib 的路径对象 | Path("outputs/frame.png") |

`HandState | None` 表示“一个 HandState 对象，或者没有数据”；`float | None` 同理。`list[EffectCommand]` 是指令列表，空列表 `[]` 表示这轮不发送指令。

Point = tuple[float, float] 是类型别名，表示恰好两个数。tuple[Point, ...] 中的省略号表示可以有任意多个 Point。类型本身不规定坐标单位，仍要遵守位置、速度等字段各自的约定。

枚举和普通字符串也要区分：使用 Pose.PINCH，而不是直接把 "PINCH" 传给要求 Pose 的公共数据类。JSON 读入后应显式转换。

## 1. 先区分类型、对象、容器和文件

| 概念 | 本项目示例 | 含义 |
| --- | --- | --- |
| 类型 | HandState | 规定一帧数据有哪些字段 |
| 对象 | hand | 某一个采样时刻的具体数据 |
| 成员变量 | self.last_hand | Controller 在多次调用之间保留的数据 |
| 容器 | deque[HandState]、list[Point] | 收集多个对象或多个坐标 |
| 局部变量 | commands、result | 本轮处理临时使用的数据 |
| 持久化文件 | JSONL、JSON、PNG | 程序退出后仍保留的录制、元信息或图片 |

一帧对应一个 HandState；一个动作或一次施咒通常跨越多帧。Pose 表示手的姿态类别，InteractionState 表示程序当前的处理阶段，它们不是同一种状态。

```text
A 产生 HandState
    → Controller 保存最新输入和必要历史
    → 确认姿态 / 记录并识别轨迹
    → 生成本轮 list[EffectCommand]
    → 主程序交给 B
B 返回 list[RenderEvent]
    → Controller.tick() 更新播放、冷却等状态
```

主程序只创建一次 Controller，再反复调用同一个对象。下面的 self.xxx 默认都在内存中，不会自动写入磁盘。

## 2. 公共基础类型与枚举：全部已定义

Point 是 tuple[float, float] 的别名，例如 (0.4, 0.5)。同样的二元组也用于 velocity；位置与速度的单位、范围不同，不能因为类型相同就混用。

| 名称 | 全部取值 | 回答的问题 |
| --- | --- | --- |
| Pose | UNKNOWN、PINCH、OPEN_HAND、FIST、OTHER | 这一帧的手是什么姿态？ |
| Mode | FREE、SPELL | 当前用自由控光还是轨迹施法？ |
| InteractionState | IDLE、RECORDING、JUDGING、PLAYING、COOLDOWN | 这次操作进行到哪一步？ |
| EffectId | FREE_LIGHT、BURST、SHIELD、LIGHTNING、PATRONUS、DARK_MARK | 要执行哪种效果？ |
| Phase | UPDATE、START、STOP、CLEAR | 对效果执行什么操作？ |
| UserAction | TOGGLE_MODE、CLEAR、TOGGLE_PAUSE、SAVE、EXIT | 用户发出了什么管理操作？ |
| RenderEventKind | FINISHED、FAILED、CANCELLED | 原来那次播放如何结束？ |
| InputKind | CAMERA、REPLAY、SYNTHETIC | 当前输入来自摄像头、回放还是模拟？ |

UNKNOWN 表示没有可用/确定的姿态类别；OTHER 表示未归类为捏合或张掌的其他姿态。输入是否有效仍以 HandState.valid 为准。

## 3. A → C：HandState 和可选 GestureEvent

### HandState：一帧手部摘要，14 个字段

A 构造对象，C 从 update(hand) 接收。C 不重新做镜像或重复执行 A 的关键点识别。

| 字段 | 类型 | 用途与单位 |
| --- | --- | --- |
| timestamp | float | 采集时刻，单调时钟秒；去重、持续时间和输入中断判断 |
| valid | bool | 这一帧是否有可用的手 |
| hand_id | int | 本期固定 0 |
| position | Point 或 None | 平滑食指指尖位置；用于控光和效果定位 |
| pinch_position | Point 或 None | 可选的平滑捏合中点；C 录制接口使用此点，当前 A 实时跟踪源不提供 |
| velocity | Point | 食指指尖速度向量，两分量单位均为画布宽度/秒 |
| speed | float | velocity 的模长；用于映射 intensity，可大于 1 |
| pinch_ratio | float 或 None | 可选的指尖距离/掌宽；SPELL 姿态判断字段，不用于 FREE 聚拢 |
| openness | float 或 None | 可选的 0～1 张开程度；无模型类别时用于几何张掌回退 |
| pose | Pose | 单帧姿态观测，尚未经过 C 的稳定确认 |
| gather_ratio | float 或 None | 旧几何兼容值，不用于决定握拳聚拢 |
| palm_position | Point 或 None | 可选的平滑掌心；握拳聚拢时作为中心，缺失时回退到 position |
| gesture | str 或 None | 模型类别，例如 Closed_Fist、Open_Palm |
| gesture_score | float | 0～1 模型分类分数；没有 gesture 时为 0 |

有效帧必须提供 [0,1] 的 position；pinch_position、pinch_ratio、openness、gather_ratio、palm_position 可缺省，坐标提供时须在 [0,1]。无效帧清空所有位置、几何及模型类别字段，pose=UNKNOWN、gesture_score=0，速度为零。恢复首帧的零速度由 A 保证。当前实时源在几何可用时提供两指 PINCH 与捏合中点；PINCH 优先于模型姿态，FREE 握拳聚拢独立使用 gesture/gesture_score。捏合几何不可用时，食指跟踪可继续有效，但不能据此开始 SPELL 录制。

三个容易混淆的情况：read() 返回 None＝没有新采样；返回 valid=False 的 HandState＝有新采样但没有可用手；抛 EOFError＝回放已结束。

### GestureEvent：预留的姿态观测通道

字段只有 pose: Pose、timestamp: float、hand_id: int。timestamp 与对应 HandState 的采样时刻相同。

默认流程已经从 HandState.pose 读取姿态，不需要再创建并处理一份 GestureEvent。它不是“已确认的施咒动作”，也不存整条轨迹。如果以后启用独立通道，需要按 (timestamp, hand_id) 配对，不能重复消费。

## 4. C → B：EffectCommand

一个对象表示一条操作指令；方法返回 list[EffectCommand]，可以为空，也可以包含多条有序指令。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| effect_id | EffectId | 哪种效果，由 C 根据模式、动作或识别结果选择 |
| phase | Phase | UPDATE 持续更新、START 启动、STOP 停止指定效果、CLEAR 全局清屏 |
| position | Point 或 None | 效果锚点；START 必填；UPDATE 的 None 表示停止新发射 |
| intensity | float | 0～1，归一化的控制强度 |
| radius | float | 半径占画布宽度的比例；0 使用默认值 |
| target_id | str 或 None | B 登记的素材键；None 使用默认目标或内置造型 |
| event_id | int 或 None | START/STOP/CLEAR 的会话内递增正整数；UPDATE 必须为 None |
| attraction | float | 0～1 聚拢程度 |
| hue | float 或 None | 0～1 色相；None 使用默认配色 |
| dispersion | float | 0～1 张掌释放包络；B 在从零转正时对现有粒子施加一次散开速度 |

commands 是主循环本轮临时列表。执行后下一轮重新建立列表，不应每帧重发上一轮的 START。当前播放的编号保存在 active_event_id 中，用于接收反馈。

同一个 _event_id 计数器服务所有一次性指令。普通清屏与模式切换不归零；新会话才同时重置 C 的编号与 B 的去重状态。

## 5. B → C：能力、反馈和统计

| 结构 | 字段与类型 | C 如何使用 | 保存多久 |
| --- | --- | --- | --- |
| EffectSpec | effect_id: EffectId；max_duration_s: float 或 None；target_ids: tuple[str, ...]；default_target_id: str 或 None | 启动时检查效果/素材可用性，获得播放上限 | 会话期间 |
| RenderEvent | source_event_id: int；kind: RenderEventKind；message: str | tick() 匹配当前 START，进入冷却或处理失败/取消 | poll_events() 取出后本轮处理 |
| RenderStats | frame_id: int；particle_count: int；active_effects: tuple[EffectId, ...] | HUD、截图元信息和性能统计 | 对应最近一次完成绘制的帧 |

get_effect_specs() 返回 tuple[EffectSpec, ...]。C 可以建立 dict[EffectId, EffectSpec] 便于按效果查询；不能把未登记的效果当成已经实现。当前 ConsoleRenderer 只登记 FREE_LIGHT 和 BURST。

max_duration_s 只有持续 FREE_LIGHT 可以为 None；有限时长效果必须提供正数上限。

RenderEvent.source_event_id 指向原始 START 的 event_id，不是 STOP 或 CLEAR 的编号。过期反馈与当前 active_event_id 不一致时忽略。

RenderStats 描述已完成的画面；第一次 draw 前 frame_id=0。不能把发出的指令数当作 particle_count。

## 6. C 的对外快照与 HUD：已定义

| 结构 | 字段与类型 | 作用 |
| --- | --- | --- |
| ControllerSnapshot | mode: Mode；state: InteractionState；paused: bool；hand_valid: bool；pose: Pose；trajectory: tuple[Point, ...]；active_event_id: int 或 None；message: str；cursor_position: Point 或 None；pen_down: bool | 把控制器当前情况交给界面；pen_down 反映当前是否允许采样，光标不是轨迹 |
| HudState | controller: ControllerSnapshot；fps: float；input_kind: InputKind；manual_trigger: bool | 主程序构造后传给 renderer.draw(hud) |

录制坐标保存在 recorder._points 列表中。Controller.snapshot() 在录制期间使用 recorder.snapshot()，在 JUDGING 期间使用 pending_trajectory。两种来源都是 tuple[Point, ...]，旧快照会保留原来的坐标。公共数据类均使用 frozen=True，坐标和轨迹字段按约定提供元组。

hand_valid 是控制器判断当前输入是否可用的标志。tick 检测到输入陈旧时将其设为 False，last_hand 保留最后一帧用于诊断。

cursor_position 是 snapshot() 每次根据 last_hand 计算的展示坐标，默认 None，不单独保存成员变量。SPELL 有效输入且处于 IDLE/RECORDING 时优先使用 pinch_position；仅 IDLE 缺少中点时回退到 position。暂停、丢手或忙碌期间隐藏。pen_down: bool 也是 snapshot() 动态计算的字段，默认 False；RECORDING 中有效 PINCH 或仍在宽限内的 OTHER/FIST 可为 True。时间使用最新采样时间与最近 tick 时间的较大者，防止无新帧时显示过期的绿色状态。B 将定位光标画为青色、捏合等待为黄色、pen_down=True 为绿色；录制暂停采样时为黄色。光标只在 HUD 中显示，不增加粒子，不写入 recorder；无 HUD 截图不包含它。

## 7. Controller 目前已经保存的变量

下表是当前 interaction/controller.py 中实际存在的成员变量，不是要求你重新定义一套公共数据类。

| 成员变量 | 类型 | 保存什么 / 生命周期 |
| --- | --- | --- |
| self.mode | Mode | 当前模式，初始 FREE |
| self.state | InteractionState | 当前阶段，初始 IDLE |
| self.paused | bool | 暂停标志，初始 False |
| self.last_timestamp | float 或 None | 最后接受的采样时间，拒绝重复/过期输入 |
| self.last_hand | HandState 或 None | 最新采样，新帧覆盖旧帧 |
| self.hand_valid | bool | 新帧更新，动作切换和输入陈旧时设为 False |
| self.pose | Pose | 当前用于交互/展示的姿态；目前从 hand.pose 更新 |
| self.pose_debouncer | StablePoseDebouncer | 保存稳定姿态、候选姿态及各自的采样时间 |
| self.pose_transition | StablePose 或 None | 只在本次采样确认状态变化时有值 |
| self._pose_mode | Mode | 上次处理防抖时的模式，检测模式切换后重置候选计时 |
| self._timing | InteractionTiming | 保存共用确认、松开例外、输入间隔和丢手时限配置 |
| self.history | deque[HandState] | 近期输入；新帧时追加并清理过期数据 |
| self.history_ttl | float | 历史保留时间，当前 0.5 秒；不是输入有效期 |
| self.recorder | TrajectoryRecorder | 录制中的坐标与起始时间 |
| self.trajectory_judge | TrajectoryJudge | 保存画布、最短路程与匹配距离配置；提供校验、预处理与完整模板识别 |
| self.templates | tuple[TrajectoryTemplate, ...] | 构造时合并基础模板和存在时的手绘模板，或复制调用方显式传入的完整序列；会话重置后保留 |
| self.pending_trajectory | tuple[Point, ...] 或 None | 正常结束后等待识别的完整轨迹 |
| self._lost_since | float 或 None | 录制期间首次连续输入不可用的采样时刻 |
| self._last_pinch_at | float 或 None | 本笔最后一次有效 PINCH 的采样时刻；仅 PINCH 刷新，张掌/UNKNOWN/丢点/取消/结束/重置后清空 |
| self.pose_grace_s | float | 录制中 OTHER/FIST 可继续采样的宽限，默认 0.15 秒，有限非负，0 表示关闭 |
| self.start_gate | StrokeStartGate | 捏合确认后的起点停稳检查器，保存 anchor: Point 或 None、since: float 或 None；不保存轨迹 |
| self._start_armed | bool | 姿态已确认、但还在等待起点停稳；这时仍是 IDLE，pen_down=False |
| self.speed_reference | float | 速度映射的参考值，当前 1.0，尚需实测 |
| self.gather_confirmation | GatherConfirmation | 依据模型类别和置信度确认握拳、退出与张掌释放 |
| self._gather_mix | float | 食指位置到掌心位置的平滑混合权重 |
| self._release_started | float 或 None | 张掌释放开始的采样时间；无释放过程时为 None |
| self._release_origin | Point 或 None | 本次张掌释放的起始位置 |
| self._last_free_position | Point 或 None | 上一次实际输出的自由控光中心 |
| self.max_recording_s | float | 单笔录制时限，暂定 10.0 秒，达到时限则取消 |
| self.max_trajectory_points | int | 单笔最多保存 600 点，追加会超过上限时取消 |
| self._event_id | int | START/STOP/CLEAR 共用的递增计数器，初始 0 |
| self.active_event_id | int 或 None | 当前等待反馈的 START 编号 |
| self.effect_specs | dict[EffectId, EffectSpec] | 会话内固定的 B 效果能力表，默认只登记 FREE_LIGHT |
| self._active_effect | EffectId 或 None | 当前播放效果，超时生成对应 STOP |
| self._last_tick | float 或 None | 上次主循环时间，用于计算活动时长 |
| self._state_elapsed | float | 当前播放或冷却累计的未暂停秒数，切换阶段时归零 |
| self._skip_elapsed | bool | 暂停切换或效果刚启动时跳过一次跨界间隔 |
| self._input_stale | bool | 同一次无新采样只发送一次停止发射指令，新采样到达时清除 |
| self.message | str | HUD 提示文字，初始空字符串 |

目前已接入新帧去重、自由控光、姿态确认、轨迹录制与识别、handle_action、tick、snapshot 和 reset_session。FREE 张掌触发已登记的 BURST；SPELL 在 JUDGING 的 tick 中识别并至多发出一次 START。播放完成后进入冷却，持续姿态等待实际变化后才允许再次触发。真实窗口与 A/B 的展示接入仍待联调。

[StablePoseDebouncer](../interaction/pose_confirmation.py) 内部用 `stable_pose` 和 `candidate_pose` 保存已确认姿态和候选姿态（`StablePose | None`），用 `stable_since` 和 `candidate_since` 保存确认时刻与候选开始时刻（`float | None`）。上次采样时间用于判断重复、倒序和断帧。未知或无效帧清空候选，断帧后从当前有效帧重新计时。候选达到阈值时只报告一次状态变化，Controller 后续用变化决定是否触发动作。

进入 SPELL 时以 `RELEASED` 为初始状态，只有有效 `OPEN_HAND` 归为结束候选；OTHER/FIST 不结束本笔，由录制分支按 pose_grace_s 决定继续采样或暂停。两种模式共用 `pinch_confirm_s`（默认 0.2 秒），只有 SPELL 张掌结束使用 `release_confirm_s`（公共默认 0.1 秒，摄像头主入口配置 0.2 秒）。`open_confirm_s` 仍为旧接口的配置字段，新判断器使用共用门槛。

GatherConfirmation 独立处理 FREE 的模型握拳，不替代上述轨迹录制防抖器。其字段 active/opened: bool、strength: float；candidate_since/release_since/uncertain_since/last_time: float 或 None；release_gesture: str 或 None。confidence/confirm_s/release_s/uncertain_s 均为 float，默认 0.55/0.12/0.10/0.30。update(hand: HandState) 返回 bool（是否已确认握拳），reset() 返回 None。新会话重建该对象；清屏、暂停切换、模式切换和无新采样导致的输入过期会调用 _reset_gathering() 清理它及释放过渡数据。

[TrajectoryRecorder](../interaction/trajectory_recorder.py) 由 Controller 持有。稳定捏合确认成功时才落笔，以当帧的 pinch_position 作为第一点，started_at 为确认时刻；之前的捏合准备动作不记录，也不从 history 回填。光标变绿后再开始移动绘制，随后追加有效捏合帧的坐标。update 与 tick 共用录制超时检查，暂停、清屏和模式切换由 handle_action 立即清理相关轨迹。

稳定张掌调用 `finish()`，取出坐标元组放入 `pending_trajectory`，进入 JUDGING。取消时调用 `cancel()`，丢弃数据并回到 IDLE。界面通过快照查看正在录制或等待识别的轨迹。输入历史 `history` 在录制中仍按保留时长清理。

### 7.1 稳定姿态枚举 StablePose

该枚举在 interaction/pose_confirmation.py 中定义，值由 Controller._classify_pose(hand) 产生。

| 枚举值 | FREE 中的输入 | SPELL 中的输入 |
| --- | --- | --- |
| PINCHED | 有效 Pose.PINCH | 有效 Pose.PINCH 且 pinch_position 非 None |
| OPEN_HAND | 有效 Pose.OPEN_HAND | 归入 RELEASED |
| OTHER | 有效 Pose.OTHER 或 Pose.FIST | 有效 Pose.OTHER 或 Pose.FIST，且 pinch_position 可用；不结束录制 |
| RELEASED | 不使用 | 仅有效 Pose.OPEN_HAND，可不提供 pinch_position |

无效帧或 Pose.UNKNOWN 转为 None，传给防抖器以清空候选。SPELL 中非张掌帧缺少 pinch_position 时也作为 None，不消耗开始信号、不当作结束。Controller.pose 仍保存 A 提供的 Pose，界面通过 snapshot().pose 读取原始观测。Controller.pose_transition 是本次调用的变化信号，每次 update 开始先置为 None。

### 7.2 StablePoseDebouncer 的成员和方法

| 成员 | 精确类型 | 初值 / 更新规则 |
| --- | --- | --- |
| stable_pose | StablePose 或 None | 独立创建时为 None，进入 SPELL 时初始化为 RELEASED |
| stable_since | float 或 None | 达到门槛、确认切换的采样时刻，初始状态尚无该时间 |
| candidate_pose | StablePose 或 None | 正在等待确认的新姿态 |
| candidate_since | float 或 None | 候选第一次连续出现的采样时刻 |
| _last_sample_at | float 或 None | 最后接受的采样时刻，拒绝重复/倒序，检查断帧 |
| threshold_s | float | 读取 pinch_confirm_s，默认 0.2 秒，FREE 和 SPELL 共用 |
| release_threshold_s | float | 读取 release_confirm_s，默认 0.1 秒，用于 RELEASED |
| max_gap_s | float | 读取 input_stale_s，默认 0.3 秒，达到该间隔就重新确认候选 |

构造器 `StablePoseDebouncer(timing: InteractionTiming | None = None)` 从配置提取三个门槛。当前实例的 threshold_s、release_threshold_s、max_gap_s 保存提取的值。

| 方法签名 | 作用 |
| --- | --- |
| update(observed: StablePose 或 None, timestamp: float) → StablePose 或 None | 只在稳定姿态发生变化的这一帧返回新值，其余情况返回 None |
| reset(initial_pose: StablePose 或 None = None) → None | 设置初始稳定姿态，清空两个时间、候选和最后采样时间 |
| interrupt() → None | 输入中断时清空候选，保留已确认姿态及上次采样时间 |

候选恢复成当前稳定姿态时，候选计时清空。无效/未知观测也会清空候选，已确认的 stable_pose 保留。持续保持同一稳定姿态时，每个新帧都返回 None，stable_since 保持确认时的值。

### 7.3 TrajectoryRecorder 的成员和方法

| 成员 / 属性 | 精确类型 | 生命周期 |
| --- | --- | --- |
| _points | list[Point] | 当前一笔的有效捏合中点，start 建立首点，append 按顺序追加 |
| _started_at | float 或 None | 本次 start 的采样时刻，finish/cancel 后恢复 None |
| started_at | float 或 None | 公开的只读属性，Controller 用于检查单笔时限 |

| 方法签名 | 作用 |
| --- | --- |
| start(point: Point, timestamp: float) → None | 清掉旧笔画并存入第一点，更新时间 |
| append(point: Point) → None | 向当前一笔追加点，尚未 start 时抛 RuntimeError |
| snapshot() → tuple[Point, ...] | 返回当前坐标副本，继续保留内部录制数据 |
| finish() → tuple[Point, ...] | 先复制完整坐标，再清空本笔，尚未 start 时抛 RuntimeError |
| cancel() → None | 直接清空本笔和时间，空闲时可重复调用 |
| __len__() → int | 支持 len(recorder)，供 Controller 检查点数上限 |

finish 返回的 tuple 可独立保留。之后 cancel 或 start 下一笔，已经返回的坐标仍然有效。输入坐标使用 HandState 已校验的归一化 pinch_position。

### 7.4 Controller 的录制分支

启用 start_settle_s 后，IDLE 收到 PINCHED 转换时仅置 _start_armed=True，并交给 start_gate.update(point, timestamp)。位置离 anchor 超过 radius 时更新 anchor/since；停留达到 settle_s 才调用 _start_recording，以当帧点落笔。start_settle_s 默认 0；摄像头主程序与采集工具共用 0.12 秒、半径 0.008 的初值。横纵距离都按画布宽度单位计算。等待中断、模式/暂停/清屏以及新会话清空门禁；输入变陈旧后必须重新确认，不继承之前的计时。准备阶段不保存或回填坐标。

| 方法签名 | 调用条件 / 状态变化 |
| --- | --- |
| _start_recording(point: Point, timestamp: float) → None | SPELL + IDLE 收到 PINCHED，调用 recorder.start，清空旧 pending，进入 RECORDING |
| _finish_recording() → tuple[Point, ...] | 稳定张掌后取出轨迹并进入 JUDGING，点数/长度检查失败时清空 pending、回到 IDLE 并展示拒识原因 |
| _cancel_recording(message: str) → None | 输入失效、超限、暂停或切换模式，清空 recorder/pending，进入 IDLE，更新提示 |
| _update_spell_recording(hand: HandState, observed: StablePose 或 None) → None | 根据动作信号、当前阶段和有效性选择上述操作，或继续 append |
| _pose_grace_active(timestamp: float) → bool | 判断是否仍在最后一次有效 PINCH 之后的宽限内；达到截止时间即 False |
| _can_sample_recording(hand: HandState, timestamp: float) → bool | 检查有效中点和姿态；PINCH 允许，OTHER/FIST 仅宽限内允许，张掌/UNKNOWN/无效或缺点不允许 |

update 的顺序为接受新时间戳、计算 FREE 指令、归类观测、更新防抖器、处理 SPELL 录制、保存最新输入。计算录制输入间隔时，last_timestamp 仍然指向上一帧。

IDLE 中定位和捏合确认只更新光标与防抖器，不保存轨迹；确认成功时才开始 RECORDING，确认帧只存一次。RECORDING 中有效 PINCH 追加 pinch_position 并刷新 _last_pinch_at；OTHER/FIST 在 timestamp < _last_pinch_at + pose_grace_s 时继续追加当前中点，达到宽限则暂停，连续误判不会刷新计时。恢复 PINCH 后立即续画原笔，无需重复开始确认。OPEN_HAND 第一帧即暂停采样，稳定确认后 finish；无效/UNKNOWN 或捏合中点不可用也立即暂停。这些中断清除 _last_pinch_at，不能用后续 OTHER 绕过丢点或张掌。持续不可用达到 lost_cancel_s 时取消，输入间隔或单笔时长超限优先于正常 finish。宽限点仍计入点数上限，不插值补点、不回填准备动作；它不负责修复真实中点偏移。

SPELL 的姿态候选仅在 IDLE/RECORDING 中累计；JUDGING/PLAYING/COOLDOWN 清空候选计时，保留已确认姿态，继续接收最新输入。回到 IDLE 后，提前捏合的手需要通过新采样重新稳定确认，避免下一笔开始信号在忙碌期间被消耗。播放失败、取消和超时后的恢复遵守相同规则。

JUDGING 保存通过点数和长度检查的 pending_trajectory，下一次未暂停的 tick 调用 recognize_trajectory 消费它。成功时按原始包围盒中心发出 START，进入 PLAYING 并清空 pending；拒识、无轨迹、未知类别映射或效果不支持时清空 pending，回到 IDLE。clear、pause 或模式切换可在识别前取消这条轨迹。

recognize_trajectory() → list[EffectCommand] 只在未暂停的 JUDGING 中工作。它读取 RecognitionResult，使用 spell_effects: dict[str, EffectId] 局部字典选择效果，映射为 circle→SHIELD、lightning→LIGHTNING、spiral→PATRONUS、s→DARK_MARK。position: Point 由原始轨迹各轴最小值与最大值的中点构成；不使用预处理坐标作为绘制位置。tick 返回空指令列表只表示本轮没有新指令，不能据此取消录制或播放。

### 7.5 已接入的动作与时间入口

构造器接受可选关键字参数 effect_specs: tuple[EffectSpec, ...] 或 None。主程序将 renderer.get_effect_specs() 传入，以启用 B 已实现的效果。能力表要求 effect_id 唯一且包含 FREE_LIGHT，默认仅启用 FREE_LIGHT。

| 入口 | 当前行为 |
| --- | --- |
| handle_action(TOGGLE_MODE) | 切换模式，清理轨迹和播放状态，发送带递增编号的 CLEAR |
| handle_action(CLEAR) | 保留模式和暂停标志，清理画面、轨迹及播放状态，编号继续递增 |
| handle_action(TOGGLE_PAUSE) | 取消轨迹和候选确认，停止持续发射，保留已有播放/冷却阶段并冻结计时 |
| handle_action(SAVE / EXIT) | 抛 ValueError，主程序负责保存和退出 |
| tick(now, events) | 检查输入陈旧、录制超时、终止反馈、播放超时和冷却，无新帧时也调用 |

tick 使用与 HandState 相同的非倒退单调时钟。超过 input_stale_s 后停止新发射并清空候选。FINISHED 转入 COOLDOWN，FAILED/CANCELLED 转入 IDLE，只有当前 active_event_id 的反馈有效。播放超过 max_duration_s + playback_grace_s 时生成 STOP，清除播放编号。暂停期间继续检查输入健康，活动时长停止累计。

## 8. Controller 后续需要的内部记忆：待实现建议

这些是内部成员名建议，不属于 A、B 必须遵守的公共接口。可以在后续实现时合并为小对象；先理解每项用途，不必一次全部写完。

| 建议变量 | 类型 | 用途 / 何时重置 |
| --- | --- | --- |
| open_armed、pinch_armed | bool | 是否允许下一次触发；触发后关闭，观察到退出相应姿态后重新允许 |

稳定确认必须依赖新采样，不能仅靠 tick 时间流逝确认手势。暂停不累计播放/冷却时长，输入陈旧仍用单调时钟判断。丢手或缺帧不等于已观察到一次完整的“退出姿态”。

history_ttl 的“历史保留时长”和 input_stale_s 的“多久没新输入就不可用”是两件事。旧帧仍在缓存不代表当前可以继续触发操作。

## 9. 轨迹校验、预处理与后续识别数据

[trajectory_judge.py](../interaction/trajectory_judge.py) 已实现校验、预处理、对应点距离、黄金分割角度搜索和 recognize 总入口，可比较全部模板并按阈值拒识。原来的根目录草稿 `trajectory judge.py` 已整理到这个可导入的模块。[trajectory_templates.py](../interaction/trajectory_templates.py) 已提供四类代码模板、原始 JSON 保存与预处理加载。识别器到 Controller 的特效指令接线已完成，真实样本标定及展示入口仍待完成。

### 已实现的数据与方法

| 结构 / 成员 | 精确类型 | 用途 |
| --- | --- | --- |
| RecognitionResult.label | str | 接受时为最佳模板类别，拒识时为 "unknown" |
| RecognitionResult.accepted | bool | 距离与类别差值门槛均通过时为 True；输入无效、无模板、距离超限或类别含糊时为 False |
| RecognitionResult.distance | float 或 None | 模板距离，尚未比较模板时为 None |
| RecognitionResult.reason | str | 匹配成功或具体拒识原因 |
| TrajectoryJudge.canvas | CanvasSpec | 画布宽高参数，默认 1280×720 |
| TrajectoryJudge.min_path_length | float | 画布宽度单位下的最短路程，默认 0.05，必须有限且大于 0 |
| TrajectoryJudge.max_match_distance | float | 可接受的最佳模板距离上限，默认 0.10，必须有限且大于 0；尚待真实样本标定 |
| TrajectoryJudge.min_match_margin | float | 不同类别前两名距离的差值下限，默认 0；必须有限且非负，同类多个模板不算竞争类别 |

RecognitionResult 是 frozen=True 的数据类。该类型属于 C 内部模块，从 interaction.trajectory_judge 导入。

| 方法 / 函数 | 输入输出 |
| --- | --- |
| path_length(points: Sequence[Point]) → float | 累加相邻点的欧氏距离，空轨迹或单点返回 0.0 |
| normalize_coordinates(points: Sequence[Point]) → tuple[Point, ...] | A 已输出 [0,1] 坐标，保留 x 并将 y 乘 H/W，得到同尺度坐标副本 |
| validate(points: Sequence[Point]) → RecognitionResult 或 None | 拒识时返回结果对象，通过初步校验时返回 None，继续等待模板匹配 |
| resample(points: Sequence[Point], n: int = 64) → tuple[Point, ...] | 沿路径等距离采样，保留起终点；拒绝点数不足、零长度或非法 n |
| rotate_to_zero(points: Sequence[Point]) → tuple[Point, ...] | 用起点指向重心的角度，绕重心旋转，返回旋转后的点 |
| rotate_by_radians(points: Sequence[Point], angle: float) → tuple[Point, ...] | 按给定弧度绕重心旋转，保持重心和点间距离；拒绝空输入和非有限数值角度 |
| scale_to_square(points: Sequence[Point], size: float = 1.0) → tuple[Point, ...] | 宽高分别映射到参考尺寸；零轴及浮点级微小轴保持为零，避免除零或放大误差 |
| translate_to_origin(points: Sequence[Point]) → tuple[Point, ...] | 将当前轨迹重心移到 (0,0)，保留点间相对位置 |
| path_distance(points1: Sequence[Point], points2: Sequence[Point]) → float | 两条非空、等长轨迹的平均对应点距离；越小越相似 |
| preprocess(points: Sequence[Point], *, n: int = 64, size: float = 1.0) → tuple[Point, ...] | 接收 A 的原始 [0,1] 坐标，校验后依次统一尺度、重采样、旋转、缩放、最后平移；无效输入抛出 ValueError |
| distance_by_angle(points: Sequence[Point], template: Sequence[Point], angle: float) → float | 已预处理轨迹按给定弧度旋转后，与模板计算对应点平均距离 |
| golden_angle_search(points: Sequence[Point], template: Sequence[Point]) → float | 在 -45° 到 +45° 搜索，区间宽度不超过 2° 时停止；每轮复用一组角度与距离，返回找到的最小距离 |
| recognize(points: Sequence[Point], templates: Sequence[TrajectoryTemplate], *, n: int = 64, size: float = 1.0) → RecognitionResult | 比较正反绘制方向，按类别取最小距离；距离不超 max_match_distance 且不同类别差值不小于 min_match_margin 才接受 |
| recognizer(points, templates, *, n=64, size=1.0) → RecognitionResult | 保留早期方法名，转调 recognize，行为一致 |

preprocess 返回独立的坐标元组，不修改输入，也不保存每一步的中间轨迹。结果重心在原点，可能包含负坐标，只用于算法比较；HUD 和特效位置仍使用原始 [0,1] 坐标。n 必须是至少为 2 的整数，size 必须是有限正数。模板与输入必须使用相同的画布约定、n、size 和处理顺序。

rotate_to_zero 和 distance_by_angle 复用 rotate_by_radians 的旋转公式。角度搜索精度 2° 与匹配距离上限 0.10 是不同参数；前者控制搜索何时停止，后者控制是否接受某一形状。

recognize 接收原始 [0,1] 轨迹及已加载、已预处理的模板集合，不在内部反复加载文件，也不改变 Controller 状态。模板点数与参考尺寸不匹配、使用 unknown 作为有效模板类别或出现非有限坐标时抛出 ValueError，表示配置错误。无效输入或空模板集合返回 accepted=False、label=unknown、distance=None；完成比较但距离超限时仍保留最佳 distance，便于调参。

| 当前局部变量 | 精确类型 | 保存位置 / 时长 |
| --- | --- | --- |
| src_points / dst_points | list[Point] | resample 内的源轨迹副本与输出列表，仅在本次函数调用期间使用 |
| metric_points / resampled_points / rotated_points / scaled_points | tuple[Point, ...] | preprocess 内的中间结果，仅在本次函数调用期间使用 |
| preprocess 返回值 | tuple[Point, ...] | 由调用方持有，供后续模板比较；不写入 Controller 成员 |

validate 返回 None 表示只通过了初步校验；recognize 始终返回 RecognitionResult。结果中的 distance=None 表示尚未进行模板比较。

Controller 构造器接受 canvas: CanvasSpec 或 None、min_path_length: float=0.05、max_match_distance: float=0.10、min_match_margin: float=0.0，并传给 trajectory_judge；start_settle_s: float=0.0 和 start_radius: float=0.008 交给 StrokeStartGate。templates: Sequence[TrajectoryTemplate] 或 None 默认调用 load_default_templates 合并 builtin.json，以及存在时的 custom.json 和 camera.json；显式传入序列则复制为 self.templates 并跳过文件加载，空序列表示不使用模板。稳定张掌结束时调用 validate，失败则立即回到 IDLE；合格轨迹在下一次未暂停的 tick 识别并消费。Controller 当前按 64 点、尺寸 1.0 比较，注入模板须使用相同参数和画布约定。

最短路程是联调初值。0.05 表示沿原笔迹移动的总路程至少达到画布宽度的 5%，在重采样和尺寸归一化之前检查。

path_length 计算单条轨迹相邻点之间的路程；path_distance 计算两条轨迹对应点之间的平均距离，不能互相替代。当前模块仅使用 Python 标准库。

### 模板数据与后续匹配

当前 TrajectoryTemplate 是 frozen=True 的内部数据类，从 interaction.trajectory_templates 导入：

| 字段 | 精确类型 | 用途 |
| --- | --- | --- |
| template_id | str | 样本唯一 ID，同类多个样本使用不同 ID |
| label | str | 类别；基础模板为 circle、lightning、spiral、s |
| raw_points | tuple[Point, ...] | 原始 [0,1] 坐标，供保存和预览 |
| points | tuple[Point, ...] | 经过现有 preprocess 的结果，默认 64 点，供匹配 |
| drawing_hint | str | 起点、方向和单笔画法说明 |
| source | str | 样本来源，生成模板为 synthetic，手绘模板默认 hand_drawn |

generate_builtin_templates(canvas: CanvasSpec 或 None = None, *, n: int = 64, size: float = 1.0) 返回 tuple[TrajectoryTemplate, ...]，当前每类一个样本。write_builtin_templates(path, canvas=None, *, overwrite=False) 保存原始坐标并返回模板；load_templates(path, judge=None, *, n=64, size=1.0) 校验文件后重新预处理，返回相同的元组结构。Controller 已用 self.templates 持有加载结果；独立 TrajectoryJudge 仍通过 recognize 参数接收模板集合。

load_default_templates(judge: TrajectoryJudge, *, directory: str 或 Path 或 None = None, custom_path: str 或 Path 或 None = None, camera_path: str 或 Path 或 None = None) 返回 tuple[TrajectoryTemplate, ...]。默认目录 DEFAULT_TEMPLATE_DIRECTORY: Path 指向项目 data/templates；先加载 builtin.json，再加载存在时的 custom.json、camera.json，两个 path 参数可分别选择鼠标和摄像头文件，使用同一 judge 校验画布并预处理。相同路径只读一次。合并过程用 seen_ids: set[str] 拒绝跨文件重复 ID，用 templates: list[TrajectoryTemplate] 收集全部样本，返回只读元组。Controller 和识别演示共用该入口。可选文件缺失时跳过，损坏或画布冲突时明确报错。新增样本保存后重新创建 Controller 生效，reset_session 保留当前快照。

加载器允许同类多个样本，要求 ID 唯一，并检查版本、来源、画布、坐标和最短路径。模板 JSON 的 schema_version 为 1，独立于公共接口版本。文件内容与生成方式见 [模板说明](../data/templates/README.md)。

TemplateLibrary 已实现，负责管理模板和保存、加载手绘样本。构造时传入一个 TrajectoryJudge，模板预处理使用其画布，默认 64 点、参考尺寸 1.0。

| 成员 / 属性 | 精确类型 | 作用 |
| --- | --- | --- |
| judge | TrajectoryJudge | 与识别阶段共享画布和预处理逻辑 |
| _templates | dict[str, TrajectoryTemplate] | 以唯一 template_id 为键保存模板；label 允许重复 |
| templates | tuple[TrajectoryTemplate, ...] | 每次读取生成一个当前集合的只读快照 |

| 方法签名 | 作用 |
| --- | --- |
| add_template(template_id: str, label: str, raw_points: Sequence[Point], drawing_hint: str = "", source_str: str = "hand_drawn") → TrajectoryTemplate | 校验元信息，复制原始坐标并预处理，写入字典后返回模板；失败时不改变库 |
| save(path: str 或 Path, *, overwrite: bool = False) → None | 保存版本、画布、ID、类别、原始点、提示和来源；不保存预处理点，默认拒绝覆盖，空库不能保存 |
| load(path: str 或 Path) → None | 完整校验文件并重新预处理后替换库；画布须与 judge 一致，失败时保留原库 |

save(overwrite=True) 先写临时文件，再替换目标文件。JSON 的 points 对应 TrajectoryTemplate.raw_points；逐模板 source 保留不同样本来源，混合库的根 source 为 mixed。旧文件没有逐模板来源时，回退到根 source。加载或添加后须重新取 library.templates 交给识别器；Controller 之前保存的元组不会自动变化。

鼠标采集工具已在 demos/draw_templates.py 接入。独立的 TemplateCapture 位于 interaction/template_capture.py，复用 TrajectoryRecorder，并在文件成功保存后才更新模板库；采集窗口独立运行，Controller 的施法状态机保持原有职责。

| TemplateCapture 成员 / 属性 | 精确类型 | 作用 |
| --- | --- | --- |
| path | Path | 要加载和追加的模板文件，默认由窗口指定为 data/templates/custom.json |
| library | TemplateLibrary | 已保存模板，启动时加载；保存成功后更新 |
| source | str | 默认 mouse；摄像头采集子类使用 camera，决定模板来源和自动 ID 前缀 |
| recorder | TrajectoryRecorder | 鼠标按下到松开期间的本笔记录器 |
| _points | tuple[Point, ...] | 松开后保留的完整原始坐标，保存失败时仍保留 |
| _last_point | Point 或 None | 避免连续重复坐标 |
| saved | bool | 本笔是否已经成功保存，避免重复点击生成重复样本 |
| is_drawing | bool | 只读属性，由 recorder.started_at 推导 |
| raw_points | tuple[Point, ...] | 当前笔迹快照，绘制中来自记录器，松开后来自 _points |

normalize_mouse_point(x: float, y: float, width: int, height: int) 返回 Point 或 None，画布外坐标返回 None。窗口据此取消移出画布的笔迹。begin(point: Point)、append(point: Point)、finish(point: Point)、clear() 均返回 None；clear 只清当前笔迹。next_template_id(label: str) 返回唯一名称 str；save(template_id: str, label: str) 返回 TrajectoryTemplate，来源为 mouse，落盘成功后才标记 saved=True。recognize() 返回 RecognitionResult，重新加载基础模板和 path 指定的已保存样本，使用 _points 识别，不修改笔迹、saved、库内容或文件；绘制未结束或没有笔迹时抛出 ValueError。

TemplateCaptureWindow 保存 capture: TemplateCapture、label/template_id/status/count: tkinter.StringVar、display_width/display_height: int，以及 canvas: tkinter.Canvas、recognize_button/save_button: ttk.Button、samples: tkinter.Listbox。鼠标事件只控制采集对象；识别按钮 / Ctrl+R 显示实际类别、接受 / 拒识、距离，不根据右侧标签决定预测结果；保存按钮调用 add_template 和 save 的完整链路。已保存笔迹再次识别会注明回代检查。采集窗口保持逻辑画布比例，归一化使用显示画布尺寸，文件元信息使用逻辑 CanvasSpec。

真实摄像头采集子类 CameraTemplateCapture 位于 interaction/camera_template_capture.py。controller: InteractionController 使用和主程序相同的 camera_profile 配置；update(hand: HandState 或 None, now: float) 每轮推进 C，返回 bool 表示本轮是否完成一笔。JUDGING 时从只读快照复制完整轨迹到 _points，再通过 handle_action 暂停 C，等待人工操作；不改变 C 的私有轨迹或状态。completed: bool 表示已完成；clear() 清理本笔并通过公共接口恢复输入，不重置会话编号。recognize() 使用包含鼠标和摄像头文件的同一模板集合，与人工标签无关。

save(template_id, label) 在 camera.json 追加 source=camera 的模板；save_evaluation(label, directory) 返回 Path，独立保存单笔 JSON，来源为 camera_evaluation。saved_as: str 或 None 记录 template/evaluation；两种用途互斥，磁盘写入失败时保留原始轨迹且不标记 saved。CameraCaptureWindow 继承鼠标窗口的显示与文件功能，禁用鼠标绘制，使用 CameraSource.read_sample() 获取同帧预览和 HandState；图片仅用于预览、不写文件，测试样本默认放 outputs/camera-evaluation，不自动加入识别库。

| 结构 | 建议内容 | 保存位置 / 时长 |
| --- | --- | --- |
| SpellLabel（建议新增的内部枚举） | circle、lightning、spiral、s、unknown | 识别模块的类别定义 |
| TrajectoryTemplate（已定义） | template_id: str；label: str；raw_points / points: tuple[Point, ...]；drawing_hint / source: str | 独立加载器返回，由 Controller.templates 或调用方持有 |
| TemplateLibrary（已实现） | judge: TrajectoryJudge；_templates: dict[str, TrajectoryTemplate]；templates: tuple[TrajectoryTemplate, ...] | 调用方持有，save/load 将原始模板写入文件并恢复 |
| templates（当前加载结果） | tuple[TrajectoryTemplate, ...] | 同类可有多个模板，使用相同预处理和点数；按类别分组的字典仍可后续添加 |
| RecognitionResult（已定义） | label: str；accepted: bool；distance: float 或 None；reason: str | 后续匹配继续使用当前结果对象 |
| spell_effects（已使用的局部变量） | dict[str, EffectId] | recognize_trajectory 内的四类映射；未配置类别不启动效果 |

distance 表示与模板的差异，越小越相似；它不是概率。点数不足等情况可以没有 distance。拒识时 accepted=False、label=unknown，并给出原因，不能默认选择最近的某个模板就启动效果。

映射约定：circle→SHIELD，lightning→LIGHTNING，spiral→PATRONUS，s→DARK_MARK。发出指令前仍需确认 B 的 effect_specs 支持该效果。

原始 trajectory 存储 [0,1] 的捏合中点，供 HUD 展示。识别预处理使用独立副本：按 H/W 统一尺度、重采样、归一化后比较；不要原地改写显示轨迹。模板与待识别轨迹必须采用同一套预处理。

确认松开后，finish 把完整轨迹复制到 pending_trajectory 并清空录制缓存；下一次未暂停的 tick 识别一次。消费后清空 pending，进入 PLAYING 或回到 IDLE。

## 10. 参数结构：已有类型与后续配置

### 已定义的公共配置

CanvasSpec：width: int=1280、height: int=720，逻辑画布尺寸须由三人保持一致。

| InteractionTiming 字段 | 默认秒数 | 含义 |
| --- | --- | --- |
| pinch_confirm_s | 0.2 | 当前防抖器的共用确认门槛 |
| open_confirm_s | 0.2 | v0.2 保留字段，当前防抖器使用共用门槛 |
| release_confirm_s | 0.1 | SPELL 明确张掌结束确认 |
| cooldown_s | 0.8 | 成功播放后的冷却 |
| lost_cancel_s | 0.3 | 连续丢手取消 |
| input_stale_s | 0.3 | 无新输入的陈旧判定 |
| playback_grace_s | 0.5 | 最长播放时间之外的反馈宽限 |
| max_animation_dt_s | 0.1 | B 单轮动画推进上限 |

这些是公共默认值，等待实测标定。Controller 将 InteractionTiming 传给 StablePoseDebouncer，由它读取共用门槛、张掌结束例外和采样间隔阈值。main.main 使用 release_confirm_s=0.2、lost_cancel_s=0.5，其他时限保持默认；识别参数使用 max_match_distance=0.12、min_match_margin=0.015。没有新帧仍按 0.3 秒输入中断处理。

### C 的录制参数与后续识别配置

| 建议参数 | 类型 | 作用 |
| --- | --- | --- |
| max_recording_s | float | 已接入，暂用 10 秒作为单次录制时限 |
| max_trajectory_points | int | 已接入，暂用 600 点作为单次可记录点数 |
| pose_grace_s | float | 已接入 Controller 构造器，默认 0.15 秒；仅对录制中的 OTHER/FIST 类别抖动提供限时采样宽限 |
| start_settle_s / start_radius | float | 已接入 Controller 与 StrokeStartGate；底层默认 0 / 0.008，摄像头共用配置为 0.12 / 0.008 |
| min_trajectory_points | int | 进入识别前的最少点数 |
| min_path_length | float | 已接入，默认 0.05，保存在 trajectory_judge 中，用于归一化前的路程校验 |
| resample_count | int | 目前通过 resample / preprocess 的 n 参数指定，默认 64；尚未新增同名成员 |
| max_match_distance | float | 已实现，默认 0.10，保存在 TrajectoryJudge 中，比较时包含等于边界的情况 |
| min_match_margin | float | 不同类别的最小得分差，默认 0，主入口使用 0.015。转角复核时比较联合得分。 |
| turn_mode | TurnMode | off 使用基础匹配，geometry 加入双向峰值与转角集中度，dtw 进一步对齐转角序列。摄像头入口使用 geometry。 |

这些值应由后续样本验证决定，不能把未测的阈值写成已验证效果。当前 FREE 色相映射为 `EffectCommand.hue = HandState.position[0]`，使用平滑食指尖横坐标；速度独立控制 intensity，模型握拳独立控制 attraction。该颜色控制不需要改变 HandState，聚拢和释放的中心过渡保留 hue。

## 11. 主程序中的数据：多数是每轮局部变量

| 名称 / 类型 | 作用 | 生命周期 |
| --- | --- | --- |
| source: PerceptionSource | 调用 A 的输入接口 | 应用运行期间，结束时 close |
| controller: Controller | 持有当前交互状态 | 整个会话只建立一次 |
| renderer: Renderer | 调用 B 的渲染接口 | 应用运行期间，结束时 close |
| key_actions: dict[str, UserAction] | 标准化键名到操作的映射，例如 tab→TOGGLE_MODE | 启动时建立，待窗口接入 |
| pressed_keys: set[str] | 记录已按下的键，过滤自动重复；松开时删除 | 跨轮保留，失焦时清理，待实现 |
| actions: list[UserAction] | 本轮新按下所产生的动作 | 每轮新建，按顺序消费 |
| hand: HandState 或 None | 本轮最新输入 | 本轮使用，必要部分交 Controller 保存 |
| events: list[RenderEvent] | 从 B 取出的待处理反馈 | 本轮交 tick，不能每轮重放旧列表 |
| commands: list[EffectCommand] | 按顺序累加 update/handle_action/tick 的输出 | 每轮新建，交 apply 一次 |
| now、previous、dt: float | 单调时间、上一轮时间与动画步长 | previous 跨轮，其余本轮计算 |
| fps: float | 实际帧率，用真实间隔统计，不使用截断后的动画 dt | 按窗口统计 |
| hud: HudState | 这次 draw 使用的界面数据 | 每次绘制构造 |
| save_requested、exit_requested: bool | 本轮是否保存/退出 | 处理后消费，待正式入口接入 |
| input_kind: InputKind | 输入来源标记 | 源不变时保持 |
| manual_trigger: bool | 本会话是否发生人工触发 | 一旦为 True，保持到新会话 |

S/Esc 由主程序消费，不传到 Controller.handle_action，也不伪造为 EffectCommand。实际操作系统键盘事件只在窗口适配层解释，公共结构保持不依赖窗口库。

source、controller、renderer 是具有方法的对象，不是存储全部历史的数据列表。三个 Protocol 只是约定这些对象应提供什么方法，不替你自动实现逻辑。

## 12. 真正需要写入文件的数据

| 数据 | 建议存储 | 责任与状态 |
| --- | --- | --- |
| 录制的 HandState 序列 | JSONL，包含版本、画布、镜像及采样元信息 | 主要由 A 实现；C 用于重放验证，规范见 data/README.md |
| 识别模板 | JSON，保存 ID、类别、原始模板点、画布、来源和格式版本 | 四类 synthetic 基础模板已生成；TemplateLibrary.save/load 支持持久保存，鼠标窗口已接入并标记来源 mouse；摄像头样本采集待接入 |
| 参数 | JSON 等明确格式 | C 的配置加载器待实现；公共配置类型已存在 |
| 作品图片 | PNG | B 提供 capture；当前控制台没有图像能力 |
| 作品元信息 | 与 PNG 同名 JSON | C 主程序保存，至少含 schema_version、frame_id、input_kind、manual_trigger、mode、state、particle_count |
| 识别验证记录 | CSV 或 JSON | C 后续记录真实标签、预测标签、接受/拒绝、距离、耗时及样本集标记 |

保存 JSON 时枚举转成 .value，元组转成数组，None 对应 null。截图和元信息使用同一次完成绘制的快照、统计，不能在两者之间先推进下一帧。已有文件不能覆盖，失败应明确提示。

识别统计可以临时使用 dict[(真实类别, 预测类别), int] 累加混淆计数，再导出表格。调参、独立验证、无效输入样本分开统计；人工/模拟触发不能计作真实识别成功。

## 13. 一次施咒的数据生命周期

| 时刻 | 数据变化 |
| --- | --- |
| 收到新帧 | 更新 last_hand/last_timestamp；向 history 追加，清理可过期历史 |
| 第一次观察到捏合 | 记录 candidate_pose 与 candidate_since，等待稳定确认 |
| 稳定捏合得到确认 | 启用停稳门禁时仍处于 IDLE；停稳后进入 RECORDING，清空本次 trajectory 并加入当帧起点 |
| 继续捏合绘制 | 每份合格的新采样追加 pinch_position，检查录制上限 |
| 确认松开 | 进入 JUDGING，将完整 tuple 保存为 pending_trajectory，等待识别 |
| 识别成功且 B 支持 | 在原始轨迹包围盒中心创建 START；记录 active_event_id/active_effect；清空 pending，进入 PLAYING |
| 识别失败 | 清理本次录制数据，设置 message，回到 IDLE，不创建 START |
| 收到匹配编号的 FINISHED | 清除当前播放编号，进入 COOLDOWN |
| 冷却结束 | 回到 IDLE；下一次触发仍须满足重新进入姿态的条件 |
| 取消、清屏、切换模式 | 清理本次轨迹和确认计时；保持会话指令计数递增 |
| 开始新会话 | 重置 C、B 和输入源的会话状态；计数器归零 |

## 14. 学习与实现顺序

1. 先掌握 Pose、HandState、Point，以及 last_hand/history/trajectory 的区别。
2. 理解 Mode、InteractionState、EffectCommand，完成自由控光。
3. 使用已接入的稳定姿态变化，添加动作触发逻辑。
4. 补轨迹上限、模板和 RecognitionResult，完成一次性识别。
5. 使用已接入的 EffectSpec、RenderEvent 和 tick，联调识别后的施法播放。
6. 接入 UserAction、ControllerSnapshot、HudState、RenderStats 和文件保存。

C01 的 mock_pipeline 和原有接口测试已迁移到当前 InteractionController，旧 DemoController 已移除。演示通过合成连续张掌输入触发 BURST；反馈单元测试使用内部启动函数建立播放夹具，真实手势触发由 test_controller_spell 覆盖。当前 Controller 的参数映射、录制与识别接线、窗口动作、输入超时及播放流程由独立测试覆盖。真实样本标定和实际窗口适配继续按后续板块实现。

## 附录 A：当前成员变量的精确类型

以下标注对应当前 Controller 成员。对象型配置在 __init__ 建立，会话数据由 reset_session 初始化。Point 来自 common.contracts，deque 来自 collections。

```python
# 配置值：创建对象时设置，reset_session 不修改它们。
self.speed_reference: float = 1.0
self.history_ttl: float = 0.5
self.max_recording_s: float = 10.0
self.max_trajectory_points: int = 600
self._timing: InteractionTiming
self.pose_debouncer: StablePoseDebouncer
self.effect_specs: dict[EffectId, EffectSpec]

# 当前交互状态。
self.mode: Mode = Mode.FREE
self._pose_mode: Mode = self.mode
self.state: InteractionState = InteractionState.IDLE
self.paused: bool = False

# 最新输入与可用性。
self.last_timestamp: float | None = None
self.last_hand: HandState | None = None
self.hand_valid: bool = False
self.pose: Pose = Pose.UNKNOWN
self.pose_transition: StablePose | None = None

# 自由控光的握拳聚拢与张掌释放。
self.gather_confirmation: GatherConfirmation
self._gather_mix: float = 0.0
self._release_started: float | None = None
self._release_origin: Point | None = None
self._last_free_position: Point | None = None

# 近期输入和完整轨迹。
self.history: deque[HandState] = deque()
self.recorder: TrajectoryRecorder = TrajectoryRecorder()
self.trajectory_judge: TrajectoryJudge
self.templates: tuple[TrajectoryTemplate, ...]
self.pending_trajectory: tuple[Point, ...] | None = None
self._lost_since: float | None = None
self._last_pinch_at: float | None = None
self.pose_grace_s: float = 0.15

# 指令计数、当前播放编号和文字提示。
self._event_id: int = 0
self.active_event_id: int | None = None
self._active_effect: EffectId | None = None
self._last_tick: float | None = None
self._state_elapsed: float = 0.0
self._skip_elapsed: bool = False
self._input_stale: bool = False
self.message: str = ""
```

Controller 成员 `self.pose_debouncer: StablePoseDebouncer` 持有独立的判断器。新会话会重置判断器的稳定姿态、候选姿态和计时。

防抖器和记录器的内部字段在各自对象上，精确类型如下。

```python
# StablePoseDebouncer
self.stable_pose: StablePose | None
self.stable_since: float | None
self.candidate_pose: StablePose | None
self.candidate_since: float | None
self._last_sample_at: float | None
self.threshold_s: float
self.release_threshold_s: float
self.max_gap_s: float

# TrajectoryRecorder
self._points: list[Point]
self._started_at: float | None

# TrajectoryJudge
self.canvas: CanvasSpec
self.min_path_length: float  # 默认 0.05
self.max_match_distance: float  # 默认 0.10
self.min_match_margin: float  # 默认 0，主入口使用 0.015
self.turn_mode: TurnMode  # 见 interaction/turn_features.py
```

## 附录 B：后续成员变量的精确类型建议

下面只声明类型，故意不填写未确定的初始化策略。实现到对应板块时再添加、赋值；不能直接读取尚未赋值的成员。

```python
# 动作触发锁。
self.open_armed: bool
self.pinch_armed: bool

# 后续 C 内部的识别参数，可集中进配置数据类。
self.min_trajectory_points: int
self.resample_count: int
```

## 附录 C：识别模块与主程序变量的精确类型建议

RecognitionResult 已在 interaction.trajectory_judge 定义，TrajectoryTemplate 已在 interaction.trajectory_templates 定义。Controller 已使用字符串类别到效果的局部映射；SpellLabel 和按类别分组的查询表仍是后续设计建议。

```python
# 当前 TrajectoryTemplate 字段。
template_id: str
label: str
raw_points: tuple[Point, ...]
points: tuple[Point, ...]
drawing_hint: str
source: str

# 当前 RecognitionResult 字段。
label: str
accepted: bool
distance: float | None
reason: str

# 当前加载结果；识别器后续可按类别进一步分组。
templates: tuple[TrajectoryTemplate, ...]

# 当前 TemplateLibrary 的成员与只读属性。
judge: TrajectoryJudge
_templates: dict[str, TrajectoryTemplate]
# templates 属性返回上面的 tuple 类型。

# recognize_trajectory 中当前使用的局部映射。
spell_effects: dict[str, EffectId]

# 一次识别时使用的局部数据。
trajectory_copy: tuple[Point, ...]
result: RecognitionResult

# 主程序持有的三个模块对象。
source: PerceptionSource
controller: Controller
renderer: Renderer

# 窗口适配层维护的按键与操作。
key_actions: dict[str, UserAction]
pressed_keys: set[str]
actions: list[UserAction]

# 本轮输入、反馈、输出和界面数据。
hand: HandState | None
events: list[RenderEvent]
commands: list[EffectCommand]
snapshot: ControllerSnapshot
stats: RenderStats
hud: HudState

# 时钟、来源与操作标志。
now: float
previous: float | None
dt: float
fps: float
input_kind: InputKind
manual_trigger: bool
save_requested: bool
exit_requested: bool

# 保存与评估；metadata 只放可 JSON 序列化的值。
output_path: Path
metadata: dict[str, object]
confusion_counts: dict[tuple[SpellLabel, SpellLabel], int]
```

`dict[str, object]` 是宽泛的类型提示，不会保证其中的值可序列化；真正写 JSON 前仍需把枚举转成字符串、元组转成数组，并拒绝不支持的对象。

## 附录 D：五个 Controller 方法的输入输出类型

以下为公共协议签名，省略号只表示省略实现。

```python
def update(self, hand: HandState) -> list[EffectCommand]: ...

def handle_action(self, action: UserAction) -> list[EffectCommand]: ...

def tick(self, now: float, events: list[RenderEvent]) -> list[EffectCommand]: ...

def snapshot(self) -> ControllerSnapshot: ...

def reset_session(self) -> None: ...
```

冒号后的类型描述传入什么，箭头后的类型描述返回什么。例如 update 接收一份 HandState，返回零条或多条 EffectCommand；reset_session 只改变对象内部状态，不返回数据。

握拳聚拢由 gather_confirmation 根据 gesture/gesture_score 确认，独立于两指轨迹录制。HandState 的 palm_position 为握拳中心，新增可选字段及兼容约定见 interfaces.md。
