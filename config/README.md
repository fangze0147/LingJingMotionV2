# 配置管理

本目录用于实际模块的配置文件。公共初始参数结构定义在 `common/contracts.py`。A 的配置位于 `perception.json`，由 `PerceptionConfig.load()` 加载，字段说明见 [A 感知模块](../docs/A_perception.md)。默认姿态阈值是联调起点，尚未完成跨人标定。

| 负责人 | 配置范围 |
| --- | --- |
| A | 摄像头、置信度、滤波 |
| C | `InteractionTiming`、速度到 intensity 的映射、握拳到 attraction 的映射、轨迹与模板阈值 |
| B | 粒子上限、强度/吸引力/色相映射、素材键、`EffectSpec.max_duration_s` |
| 三人 | `CanvasSpec` 逻辑画布尺寸及宽高比 |

`CanvasSpec` 默认 1280×720。`InteractionTiming` 包含捏合/张掌确认、松开确认、冷却、丢手取消、输入陈旧、反馈宽限和动画 dt 上限，具体数值与时钟语义见 [接口约定](../docs/interfaces.md#63-时间参数)。B 的效果时长由能力清单提供，C 不重复硬编码一份。

调参时记录设备、样本集、参数值及验证结果；不把调参样本当成独立验证样本。修改共享单位或字段须同步接口文档和测试。

## 自由控光参数

speed_reference=1.0 控制食指速度到 intensity 的映射。两指映射参数已从自由控光移除。握拳置信度及进入、释放时序定义在 interaction/gather_confirmation.py，见 [自由控光说明](../docs/free-control.md)。这些参数是默认设置，不代表跨人识别率结论。

## 已提供的独立轨迹识别参数

| 参数 | 默认值 | 设置位置 |
| --- | --- | --- |
| min_path_length | 0.05 | TrajectoryJudge 构造器，检查原笔迹的画布宽度单位路程 |
| max_match_distance | 0.10 | TrajectoryJudge 构造器，接受最佳匹配距离小于等于此值的结果 |
| n | 64 | load_templates / recognize 的关键字参数，模板与输入必须一致 |
| size | 1.0 | load_templates / recognize 的关键字参数，预处理参考尺寸，模板与输入必须一致 |

识别示例：`python -m demos.recognize_templates --threshold 0.10`，与 Controller 共用 load_default_templates，合并 builtin.json 和存在时的 custom.json。最大匹配距离是绝对坐标距离，不是概率；改变参考尺寸后需要相应调整并重新验证阈值。模板自身回代用于接线校验，真实手势须使用独立样本标定。InteractionController 构造器已接受 min_path_length、max_match_distance 并传给识别器；templates 可传入完整的预处理模板序列，省略时加载合并库，显式传入空序列可禁用模板。新增样本保存后需重新创建 Controller，reset_session 不重新读取文件。Controller 当前使用 64 点、尺寸 1.0，注入模板必须与此一致。tick 已将识别结果转换为 EffectCommand，效果仍须由 B 的能力表登记。
