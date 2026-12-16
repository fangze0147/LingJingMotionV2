# 基础轨迹模板

`builtin.json` 包含代码生成的四个单笔样本，来源统一标记为 `synthetic`，不是摄像头采集数据。它们用于打通模板加载和匹配流程，真实手势的识别率与拒识阈值仍需另行验证。

| 标签 | 模板 ID | 画法 | 原始点数 |
| --- | --- | --- | --- |
| circle | circle_generated_01 | 顶部起笔，顺时针一圈，回到起点 | 129 |
| lightning | lightning_generated_01 | 右上起笔，向左下、向右、再向左下，一笔完成 | 4 |
| spiral | spiral_generated_01 | 外圈顶部起笔，顺时针向内一圈半 | 193 |
| s | s_generated_01 | 右上起笔，先画上半弯，再画下半弯，到左下结束 | 129 |

生成公式位于 [trajectory_templates.py](../../interaction/trajectory_templates.py)。圆和螺旋先在实际画布的正方形区域绘制，再换算成 [0,1] 坐标，因此在默认 1280×720 画布上显示为圆形。

## 文件格式

模板文件独立使用 `schema_version: 1`，与公共接口版本分开。根字段为：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| schema_version | int | 当前为 1 |
| source | str | 文件来源；单一来源使用 synthetic / hand_drawn 等值，混合来源使用 mixed |
| canvas | object | 原始坐标所属画布的 width、height |
| templates | list[object] | 全部模板，同一类别可有多个样本 |

每个模板保存 `id: str`、`label: str`、`drawing_hint: str`、`source: str` 和 `points: list[list[float]]`。ID 必须唯一，label 可以重复，unknown 是拒识结果的保留类别。drawing_hint 可以为空字符串。旧文件没有逐模板 source 时，加载器使用根字段 source；新保存的文件逐条保留来源。

JSON 中的 points 对应程序中的 raw_points，按绘制顺序保存原始 [0,1] 坐标；文件不保存预处理结果，也不保存默认接受阈值。加载时使用原始点重新预处理。

## 管理、保存和恢复手绘模板

### 真实摄像头采集

```powershell
.\.venv\Scripts\python.exe -m demos.capture_camera_templates
```

启动前先关闭主程序，避免争用摄像头。窗口沿用主程序同一套 CameraSource/HandProcessor、CanvasSpec 和 C 的录制门禁、姿态宽限及结束规则；共用配置位于 interaction/camera_profile.py。捏合确认后还需在小范围停稳，等光标变绿再画，稳定张掌结束；准备阶段的漂移不会进入笔迹。

画完后冻结本笔并显示预测类别和距离。人工选择真实类别（s、lightning、circle、spiral），Ctrl+S 加入 camera.json，source 标记为 camera；Ctrl+E 只保存独立测试到 outputs/camera-evaluation，source 标记为 camera_evaluation，文件不会被默认加载。同一笔不允许同时用于模板和独立测试。Esc 清理当前笔迹并准备下一笔，不删除已保存数据。保存的是 A→C 实际使用的原始归一化轨迹，不是截图，也不是识别预处理后的点；摄像头画面仅用于预览。

camera.json 与已有的鼠标 custom.json 分开保存；每次保存先重新加载以保留已有样本，失败后保留本笔供重试。默认识别与主程序一样合并 builtin.json、custom.json、camera.json；新增样本后重启主程序生效。可通过 --output 选择另一份摄像头模板文件，--evaluation-dir 更改测试目录，--camera/--backend/--model 选择设备或模型，--config 选择 A 的配置；使用自定义 A 配置时，主程序也应保持一致。--check 只校验配置和模板，不打开摄像头或窗口。

先用不同的实际笔迹补充 S 和闪电模板，并另外采集独立测试。采集工具和门禁的自动化测试不代表真人准确率；实际画出来的闪电若被平滑成类似 S 的曲线，仍可能拒识或混淆，需要查看笔迹和独立样本再标定。

### 鼠标采集

鼠标采集工具已提供。在仓库根目录运行：

```sh
python -m demos.draw_templates
```

在画布内按住左键绘制，松开后点击“识别这一笔”（Ctrl+R），查看预测类别、接受 / 拒识结果和匹配距离。这一步只测试新轨迹，不会把它加入模板库，也不需要预先选择类别。右侧类别仅用于保存样本。

需要把本笔作为新模板时，选择正确类别后点击“保存此样本”（Ctrl+S）。类别下拉框提供 circle、lightning、spiral、s，也允许输入其他类别；样本名称自动生成，可手动修改。新类别还需在 Controller 中配置到特效的映射，才能触发相应特效。

识别时重新读取基础模板和当前采集文件中已保存的模板；默认文件为 custom.json，与 Controller 的默认识别集合一致。--output 指定其他文件时，识别使用该文件与基础模板的合并集合。已经保存的同一笔也可再次识别，但界面会注明“回代检查”；检验泛化效果时应重画新的一笔，先识别再决定是否保存。

默认保存到 data/templates/custom.json，启动时加载已有样本，每次保存追加本笔，保留已有模板。Esc /“重画这一笔”只清理当前笔迹；移出画布会取消本笔，避免断点拼接。短轨迹、重复名称或写入失败会显示提示，保存失败时保留当前笔迹供修改和重试；已成功保存的同一笔不能重复保存。

指定文件或自定义逻辑画布：

```sh
python -m demos.draw_templates --output data/templates/custom.json --width 1280 --height 720
```

采集窗口保持画布比例，鼠标像素按显示尺寸归一化，文件记录逻辑画布尺寸。重新打开时须使用匹配的 --width / --height，默认与项目的 1280×720 一致。窗口使用 Python 的 tkinter；Windows 官方 Python 通常包含该组件，无需新增 pip 依赖。启动前可运行 `python -m tkinter` 检查当前解释器是否提供它。

鼠标采集来源标记为 mouse，便于与 synthetic、其他手绘或摄像头样本区分。鼠标样本可用于扩充模板，不计作真实摄像头识别准确率。默认不会改写 builtin.json；将自定义库交给 Controller 的方法见下文。

TemplateLibrary 使用传入的 TrajectoryJudge 预处理样本，并保存其画布尺寸。raw_points 来自一笔完整绘制，例如 TrajectoryRecorder.finish() 的返回值；鼠标采样时先转换为 `(mouse_x / width, mouse_y / height)`。

```python
from common.contracts import CanvasSpec
from interaction.trajectory_judge import TrajectoryJudge
from interaction.trajectory_templates import TemplateLibrary

judge = TrajectoryJudge(CanvasSpec(width=1280, height=720))
library = TemplateLibrary(judge)

# raw_points 是你已经采集完成的一笔轨迹。
template = library.add_template("circle_hand_01", "circle", raw_points)
library.save("data/templates/custom.json")

# 下次启动：创建库，加载文件后重新生成用于匹配的 64 个点。
restored = TemplateLibrary(judge)
restored.load("data/templates/custom.json")
result = judge.recognize(raw_points, restored.templates)
```

add_template 返回新模板，drawing_hint 默认 ""，source_str 默认 "hand_drawn"。坐标会复制为独立元组；原始列表后续变化不会影响模板。重复 ID、空 ID / 类别、unknown 类别、无效来源或轨迹会抛出 ValueError，库保持不变。

save 默认拒绝覆盖已有文件，抛出 FileExistsError；空库不能保存。明确需要更新文件时使用 `library.save(path, overwrite=True)`，先写完临时文件再替换目标。文件保存原始点、ID、类别、提示、来源、版本和画布，重新加载后的预处理结果不依赖旧的处理结果。

load 会完整校验并替换当前库，返回 None；文件损坏、ID 重复、轨迹无效或画布与 judge 不匹配时，原有库保持不变。扩充已有文件时，依次调用 load、add_template、save(overwrite=True)。Library 当前使用 64 点、参考尺寸 1.0；需要自定义 n / size 时使用下方独立 load_templates 接口，并确保识别端参数一致。

templates 属性返回当前模板元组快照。将它传入 recognize，或作为 InteractionController 的 templates 参数并使用相同 canvas。Controller 创建时默认合并 builtin.json，以及可选的 custom.json、camera.json；已有对象持有的快照不会随文件变化自动更新，新增样本保存后需重新创建 Controller 才会加载。reset_session 保留已加载模板，不重新读取文件。

## 加载使用

在仓库根目录运行：

```python
from interaction.trajectory_judge import TrajectoryJudge
from interaction.trajectory_templates import load_default_templates

judge = TrajectoryJudge()
templates = load_default_templates(judge)

for template in templates:
    print(template.label, len(template.raw_points), len(template.points))
```

load_default_templates(judge) 依次加载 builtin.json，以及存在时的 custom.json、camera.json，返回 `tuple[TrajectoryTemplate, ...]`。可以用 custom_path 选择鼠标文件、camera_path 选择摄像头文件；同一路径只加载一次。同类允许多个样本，跨文件 ID 必须唯一；文件不会被合并改写。可选文件不存在时跳过，存在但损坏、画布不匹配或 ID 冲突时会报错，不会静默跳过。

每个对象同时保留原始坐标 raw_points 与预处理后的 points，默认处理成 64 点、参考尺寸 1.0，最终重心位于原点。独立 load_templates(path, judge) 仍可只加载指定文件，并通过 n / size 调整参数，例如 `load_templates(path, judge, n=32, size=2.0)`；待识别输入须使用相同参数。

加载器检查文件版本、来源、画布、重复 ID 和轨迹有效性。提供 judge 时，它的画布必须与文件一致；不提供时，根据文件中的画布创建预处理器。

## 一次识别

```python
from interaction.trajectory_judge import TrajectoryJudge
from interaction.trajectory_templates import load_default_templates

judge = TrajectoryJudge(max_match_distance=0.10)
templates = load_default_templates(judge)
result = judge.recognize(templates[0].raw_points, templates)
print(result.label, result.accepted, result.distance, result.reason)
```

实际使用时，将示例中的 raw_points 换成一笔完整绘制的原始坐标。recognize 会比较正反绘制方向，与所有模板匹配并按类别取最小距离，返回一个 RecognitionResult；原有 recognizer 方法名仍可使用。输入不合格、未加载模板、距离超限或不同类别过于接近时，accepted=False、label=unknown。未进行模板比较时 distance=None。正反方向匹配不等于镜像匹配。

`min_match_margin` 默认 0。摄像头主入口使用 max_match_distance=0.12、min_match_margin=0.015，默认对距离接近的 S 和闪电用转角特征复核。复核时比较不同类别的最佳联合得分，其他情况比较不同类别的最佳原始距离。鼠标工具保留识别器默认值 0.10、0，关闭复核。可用 `demos.capture_camera_templates --blind` 在隐藏预测的情况下采集测试笔迹。详见 [独立评估步骤](../../docs/spell-accuracy.md)。

默认 max_match_distance=0.10 仅为联调初值。模板与候选使用不同点数、不同参考尺寸，或模板包含非有限坐标时，属于配置错误，会抛出 ValueError；不要将配置错误当成普通手势拒识。自定义 n、size 时，加载模板和 recognize 必须传入相同值。识别器本身只返回结果；Controller 已在 JUDGING 的 tick 中调用它，将成功结果映射为 B 支持的 START 指令，位置取原始轨迹包围盒中心。

InteractionController 默认调用 load_default_templates，使用本目录的基础模板及已有手绘模板。也可通过构造器的 templates 参数注入完整模板序列；显式传入序列会跳过默认文件加载，空元组表示不使用模板。配置模板在 reset_session 后保留。Controller 当前识别参数为 64 点、尺寸 1.0，注入模板须使用相同参数。

运行 `python -m demos.recognize_templates` 可查看合并后的模板总数、逐个样本的回代匹配结果，以及直线和过短轨迹的检查。模板自身回代仅验证加载和识别接线，不计作独立识别准确率。阈值校准和准确率验证仍须使用未加入模板库的新样本。

## 重新生成与预览

```powershell
python -m demos.generate_templates --overwrite
```

默认写入 `data/templates/builtin.json` 和 `outputs/trajectory-templates.svg`。SVG 可用浏览器打开：绿色点是起笔位置，橙色圈是结束位置，三角箭头表示绘制方向。

通过 `--output`、`--preview` 可指定输出路径，通过 `--width`、`--height` 可指定画布。默认保留已有文件，显式传入 `--overwrite` 才重新生成。手绘样本另存文件，避免与生成文件混用。
