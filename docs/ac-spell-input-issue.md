# A/C 施咒模式输入对接问题报告

- 报告日期：2026-12-04
- 检查基线：本地 `feat/c01-contracts` 分支，HEAD 为 `8ca3f13`，结合当前工作区代码。
- 问题状态：A 的代码修正已合并，合成输入验证通过；真人摄像头验收待完成。
- 影响范围：实时摄像头输入进入 C 的 SPELL 轨迹录制流程。
- 优先级：阻塞实时施咒功能联调。

## 修复进展（2026-12-04）

A 在 `82113d8` 中恢复实时捏合中点、捏合比例和可用张开程度，并将 PINCH 几何判断置于模型姿态之前；捏合中点独立平滑，局部几何失效时清空相应字段。该修正已合并到本地 `feat/c01-contracts`，合并提交为 `5b2529c`。

C 已恢复到回退前的完整 Controller，重新具备模型握拳聚拢、释放过渡和 14 个默认模板的合并加载。272 项测试通过，包含 A 新增的摄像头适配层到 C 的捏合录制/松开、分类优先级及 FREE 回归测试。实际摄像头识别表现和参数仍需实机验收。

以下第 1～7 节保留修复前的问题、复现数据及验收清单，供追溯对照。

## 1. 问题结论

C 当前按“稳定捏合开始录制，松开后结束并识别”的设计工作，需要 A 提供 `Pose.PINCH` 和非空的 `pinch_position`。

A 最新的实时摄像头链路改为提取食指尖、掌心，并根据模型类别输出握拳、张掌等姿态。该链路不再计算捏合比例和捏合中点，也不生成 `Pose.PINCH`。

因此，实时输入不能满足 C 的开始录制条件。用户可以切换到 SPELL，但 C 无法从 `IDLE` 进入 `RECORDING`，后续轨迹识别和施咒特效也无法通过这条输入链路触发。

## 2. 原约定与变更历史

历史 C01 文档的状态为“C 提交的可执行评审稿，尚未取得 A、B 的评审确认”。以下按已入库的设计与实现进行对照。

| 检查点 | 历史记录 | 说明 |
| --- | --- | --- |
| C01 接口约定 | `4fc8a15` | 有效帧提供捏合中点、捏合比例和姿态；姿态重叠时 PINCH 优先 |
| A 的早期实时链路 | `2ff94e5` | 摄像头调用 `hand_state_from_points()`，再由 `HandProcessor` 判断捏合并平滑数据 |
| A 的实时方案调整 | `9c8223d`，2026-12-02 | 切换为 Gesture Recognizer，摄像头改用 `tracking_state_from_points()`，服务食指跟随和握拳聚拢/释放 |
| 本地合并 | `8ca3f13`，2026-12-03 | 合入 A 的新实时链路，同时保留 C 原有的捏合录制流程 |

原约定与当前实时输出的主要差异如下：

| 项目 | 原 C01 约定 / C 当前依赖 | A 当前实时实现 |
| --- | --- | --- |
| `position` | 原约定为掌心；C 的 SPELL 录制另用 `pinch_position` | 平滑后的食指尖，关键点 8 |
| `pinch_position` | 平滑后的拇指尖 4、食指尖 8 的中点；有效帧中未捏合时也输出 | `None` |
| `pinch_ratio` | 两指距离除以掌宽，用于判断捏合 | `None` |
| `pose` | A 提供 PINCH 等单帧分类；C 做持续时间确认 | 可信 Closed_Fist / Open_Palm 映射为 FIST / OPEN_HAND，其余有效输入为 OTHER |
| 录制开始 | 稳定捏合约 0.2 秒，且有轨迹点 | 不具备上述两个输入条件 |
| 录制结束 | 稳定松开约 0.1 秒后结束并判断 | 当前受开始条件阻塞，尚不能进入完整实时录制流程 |

时间参数是当前默认配置，仍需真人样本标定。

## 3. 代码依据

### 3.1 A 早期具备捏合几何计算

[perception/features.py](../perception/features.py) 中的 `hand_state_from_points()` 仍保留以下计算：

```python
pinch_ratio = distance(points[4], points[8]) / palm_width
pinch_position = center((4, 8))
```

距离计算会考虑画布宽高比。早期摄像头链路将这些几何量送入 `HandProcessor`，按进入/退出阈值分类为 PINCH，并平滑轨迹点。C 再执行跨采样的稳定确认。

### 3.2 A 当前实时链路采用另一套提取函数

[perception/camera.py](../perception/camera.py) 的 `CameraBackend.next_sample()` 当前调用：

```python
raw = tracking_state_from_points(points or None, captured)
```

[perception/features.py](../perception/features.py) 的 `tracking_state_from_points()` 只填写食指尖和掌心：

```python
return HandState(
    timestamp, True,
    position=center((8,)),
    palm_position=palm,
)
```

`pinch_position`、`pinch_ratio` 等字段保留默认值 `None`。旧几何函数仍存在，但当前摄像头采样不调用它。

### 3.3 只补坐标，还不足以恢复 PINCH 分类

[perception/processing.py](../perception/processing.py) 当前先处理可信模型类别：

```python
if raw.gesture == 'Closed_Fist' and raw.gesture_score >= .55:
    pose = Pose.FIST
elif raw.gesture == 'Open_Palm' and raw.gesture_score >= .55:
    pose = Pose.OPEN_HAND
elif raw.gesture is None and raw.pinch_ratio is not None and raw.pinch_ratio <= pinch_limit:
    pose = Pose.PINCH
```

几何 PINCH 回退分支要求 `raw.gesture is None`。即使恢复捏合比例和中点，保留模型类别时也未必能输出 PINCH。修复需要一起约定模型类别、几何捏合以及 FIST/PINCH 重叠时的分类优先级。

### 3.4 C 的录制门禁仍采用原设计

[interaction/controller.py](../interaction/controller.py) 的 `_classify_pose()` 将 `Pose.PINCH` 转换为待稳定确认的 `StablePose.PINCHED`。

`_update_spell_recording()` 的开始条件为：

```python
point = hand.pinch_position
if self.state == InteractionState.IDLE:
    if self.pose_transition == StablePose.PINCHED and point is not None:
        self._start_recording(point, hand.timestamp)
```

“稳定捏合转换事件”和“非空轨迹点”缺一不可。当前实时输入两项均不满足，因此持续停在 IDLE。

## 4. 对照实验与验证边界

本次直接构造 21 个归一化关键点，使拇指尖 4 与食指尖 8 重合；分别使用新旧提取函数，经当前 `HandProcessor` 后输入同一个版本的 `InteractionController`。每组使用新的处理器与控制器，先切换到 SPELL，再以 0.05 秒间隔发送 10 个采样。

| 输入路径 | 最后姿态 | 捏合中点 | 捏合比例 | C 最后状态 | 已记录点数 |
| --- | --- | --- | --- | --- | --- |
| 旧几何函数，无模型类别 | PINCH | 有坐标 | 0.0 | RECORDING | 6 |
| 当前提取函数，无模型类别 | OTHER | None | None | IDLE | 0 |
| 当前提取函数，注入可信 Closed_Fist | FIST | None | None | IDLE | 0 |
| 旧几何函数，注入可信 Closed_Fist | FIST | 有坐标 | 0.0 | IDLE | 0 |

第四组说明，仅恢复几何字段、保持当前模型分类优先级，仍可能无法进入录制。

实验使用合成关键点和人为指定的模型类别，没有访问摄像头，也没有运行模型推理。它验证输入结构、分类分支和录制门禁之间的关系；真人捏合识别准确率、遮挡表现和端到端施咒体验仍需实机验收。

本次还运行了现有测试：

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

结果：266 项测试通过。现有测试包含几何特征、带 PINCH 的合成/历史输入及轨迹模块验证；通过这些测试，仍不能证明当前实时摄像头链路能够生成 SPELL 所需输入。

可复查的相关测试见 [test_perception_features.py](../tests/test_perception_features.py) 和 [test_perception_integration.py](../tests/test_perception_integration.py)。

## 5. 影响与原因

- **用户表现**：切换到 SPELL 后，捏合移动也不能启动轨迹录制；因此没有完整轨迹进入 JUDGING，也没有识别成功后的 START 命令。
- **直接原因**：A 当前输出的姿态和坐标字段不满足 C 的录制门禁。
- **集成原因**：A 更换实时输入方案后，C 的录制契约和端到端验证未同步补齐。公共数据类允许捏合字段为 None，数据能通过类型和范围检查，但不具备实时 SPELL 能力。
- **能力范围**：本问题直接阻塞实时 SPELL。FREE 的食指跟随、模型握拳聚拢和张掌释放使用另一组输入，修复时需回归验证这些行为。
- **可复用部分**：C 的稳定确认、轨迹记录、$1 识别算法、模板库和 B 的特效执行接口仍可沿用，是否完成实机验收需另行验证。

当前 [interfaces.md](interfaces.md) 第 6.2 节和 [A_perception.md](A_perception.md) 已记载实时输入不提供 PINCH 的限制；该限制需要落实为可用的接入方案。

## 6. 修复方案与分工建议

### 方案一：保留“捏合画轨迹”设计

建议优先按原交互设计评估此方案，减少对 C 状态机和使用方式的改动。

1. A 在当前实时链路中补充捏合比例和捏合中点，保留食指尖、掌心、模型类别等现有输出。
2. A、C 明确 PINCH 的进入/退出阈值，以及 PINCH 与模型 FIST/OPEN_HAND 同时满足时的优先级或互斥条件，避免握拳误触发录制。
3. A 输出单帧姿态与坐标；C 继续负责 0.2 秒开始、0.1 秒松开等时间确认和轨迹生命周期。
4. 更新接口文档和相应测试，再进行真实摄像头联调。

### 方案二：重新约定开始/结束动作与轨迹点

A、C 共同选择当前输入能够稳定提供的录制手势，并约定使用食指尖或掌心作为轨迹点。随后同步修改 C 的稳定确认映射、录制门禁、轨迹采样、文档和测试。

该方案会改变现有交互语义，需要重新验证开始、持续、松开、丢手、暂停和模式切换行为。

| 协作方 | 需要完成的工作 |
| --- | --- |
| A | 实时输出所选手势分类与轨迹点；处理滤波、遮挡和无效输入；记录分类阈值 |
| C | 对齐录制门禁与稳定确认；组织主循环、轨迹识别和命令传递 |
| A、C 共同 | 明确字段含义、分类优先级、失效处理和验收样本；同步协议及集成测试 |
| B / 三方联调 | 验证 START、播放反馈、暂停、清屏和播放结束的完整命令链路 |

## 7. 验收条件

- [ ] 实时有效采样能提供所选录制手势及非空轨迹坐标，字段语义与文档一致。
- [ ] 按方案一验收时，稳定捏合达到阈值后仅启动一笔录制；瞬时抖动不启动。
- [ ] 录制过程中持续追加正确坐标；稳定松开后结束一笔，并只识别一次。
- [ ] 有效模板手势能走完 `IDLE → RECORDING → JUDGING → PLAYING → COOLDOWN → IDLE`。
- [ ] 短暂丢手、长时间无输入、暂停、清屏和模式切换按约定暂停采样或取消录制。
- [ ] FREE 的食指跟随、握拳聚拢、张掌释放通过回归验证。
- [ ] 新增覆盖当前实时数据生成路径的 A→C 集成验证，并完成真人摄像头验收。
- [ ] 接口文档、数据结构说明和测试同步更新，记录 A/C 对接确认结果。
