# 灵境 LingJing Motion Canvas

A 感知模块已提供摄像头、平滑、速度、基础姿态、丢手恢复、录制回放、采样清单和对比报告。直接运行 `demos/camera_landmarks.py`，技术细节与模块接入见 [A 感知模块](docs/A_perception.md)。姿态阈值采用默认配置，跨人标定尚未完成。

摄像头体感魔法光影课程项目。单人单手输入，通过自由控光和单笔轨迹施法驱动 2D 粒子效果。

## 当前状态

公共接口为 C01 v0.2。A 已提供摄像头输入、平滑、手势分类和录制回放；B 已提供粒子、图形效果及截图接口；C 已提供姿态防抖、轨迹录制、模板识别、窗口动作接口、输入超时和播放反馈。FREE 使用食指指尖跟随、模型握拳聚拢和张掌释放，并保留已登记 BURST 的稳定张掌触发；SPELL 在稳定张掌后的 JUDGING 中识别，成功且 B 支持时发出一次 START。`main.main` 已提供摄像头窗口主入口及按键接线；`demos.hand_particles` 保留为 A/C/B 自由控光示例。A 实时源已补齐两指 PINCH、捏合中点和捏合比例，已通过当前摄像头适配层到 C 的合成输入验证；真人摄像头识别表现和阈值仍需实机标定。

录制结束已接入点数、坐标和最短路程校验。过短轨迹返回 RecognitionResult，清空本次数据并提示重画；其余轨迹由 Controller 调用 `recognize(points, templates)` 完成形状匹配。成功时使用原始轨迹包围盒中心作为特效位置，清空待识别数据并进入 PLAYING；拒识、未配置类别或效果不可用时回到 IDLE。识别器本身就是模板分类器，比较正反绘制方向，按类别取最小距离；可用 `min_match_margin` 拒绝前两类距离过近的模糊结果。默认最短路程为画布宽度的 5%，最大接受距离为 0.10、类别差值门槛为 0；摄像头主入口分别配置后两者为 0.12、0.015，均待真实输入标定。预处理默认取 64 点、参考尺寸 1.0，最后将重心移到原点。原有 `recognizer()` 方法名保留并转调相同流程。

已生成圆、闪电、外向内螺旋、S 形各一个基础模板，保存原始坐标及 synthetic 来源。使用 `load_templates()` 加载时转换为 64 点，可供后续逐个比较；同一类别允许多个样本。`TemplateLibrary` 已支持添加自定义样本、save 保存原始坐标及画布、load 校验后重新预处理；默认保留已有文件，支持单库混合保存手绘与生成样本的来源。生成、保存与加载方法见 [模板说明](data/templates/README.md)。

## 快速开始

摄像头入口默认在 S 与闪电容易混淆时复核转角峰值和集中程度。演示版可加 `--turn-mode dtw` 对齐转角序列，或用 `--turn-mode off` 切回基础匹配。在项目根目录运行 `.\.venv\Scripts\python.exe -m demos.evaluate_spells` 可比较三版的正确率、误判、拒识和匹配耗时。实验范围、逐笔变化和独立盲测步骤见 [S 与闪电识别实验](docs/spell-accuracy.md)。

已在 Windows x64、Python 3.12.14 上验证。首次安装时，在项目根目录用 Python 3.12 创建虚拟环境。以下示例使用本机的 `python3.12.exe`，使用 Python 启动器的机器可将第一行改为 `py -3.12 -m venv .venv`。

```powershell
python3.12.exe -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

已有环境可直接使用下方命令。若缺少 `assets/models/gesture_recognizer.task`，先按 [模型配置](docs/A_model_setup.md) 下载。第一行用空白帧检查模型，第二行启动主程序并打开摄像头。

```powershell
.\.venv\Scripts\python.exe -m demos.camera_landmarks --check
.\.venv\Scripts\python.exe -m main.main
```

离线示例可用 `-m demos.free_control`、`-m demos.recognize_templates` 和 `-m demos.draw_templates` 分别运行自由控光模拟、模板检查和鼠标手绘工具。

录屏演示版可双击根目录的 `启动录屏演示.cmd`，或运行：

```powershell
.\.venv\Scripts\python.exe -m main.demo_recording
```

演示版复用同一次摄像头采集，在游戏左下角显示等比例实时小窗；无需同时开启摄像头调试窗口。按 V 隐藏/显示小窗，按 S 保存的截图包含小窗。暂停只停止游戏动画，摄像头预览继续刷新；暂时没有新帧时保留最近画面，超过 0.5 秒显示等待提示。其他按键与原入口一致。可加 `--mode spell` 直接进入施咒模式，`--camera 1` 选择其他摄像头。启动前退出占用设备的主程序或模板采集工具。该入口独立于 `main.main`，不改变 A 的采集和 C 的识别规则；录制视频使用系统录屏或 OBS 捕获游戏窗口。

Tab 切换 FREE/SPELL，C 清屏，空格暂停/恢复，S 保存当前画面及同帧 JSON 元信息，Esc 或关闭窗口退出。按键过滤同一次长按的重复事件；截图保存在被 Git 忽略的 `outputs/`，每次使用独立文件名。SPELL 的操作为：先用青色光标定位，捏合后保持位置、等待黄色光标变绿，再移动绘制，稳定张掌结束。捏合确认期间不记录坐标；确认成功时才以当前捏合中点作为第一点，不回填准备动作。张掌、UNKNOWN、无效帧或中点缺失均立即暂停采样。主入口使用 0.2 秒捏合确认、0.2 秒张掌确认、0.5 秒连续丢手取消。无新采样仍按 0.3 秒判定输入中断。光标只属于 HUD，暂停、丢手及忙碌期间隐藏，不进入轨迹或无 HUD 的作品截图。

摄像头在平滑前用腕点与四个指根核对笔尖跳动。录制时，OTHER/FIST 默认可容忍 0.15 秒。若两指仍靠近且姿态是 OTHER，默认允许继续到上一次有效捏合后的 0.35 秒。超过宽限暂停加点，重新捏合可继续。运行 `python -m main.demo_recording --mode spell --turn-report`，按 Esc 后可查看掌部下转与随后向下转弯的关系。加 `--no-pen-guard` 可关闭手形辅助做对照。见[手形辅助与转弯实验](docs/spell-pen.md)。

鼠标样本与空中绘制的采样噪声、平滑和动作幅度不同。鼠标能识别不能证明摄像头准确率；应使用同一摄像头处理流程采集实际轨迹，人工确认类别后补入模板，用另外的未保存样本评估。短暂姿态抖动、捏合准备与落笔分离、光标反馈及平滑后的闪电/S 已有合成输入回归测试，不能替代真人验证。

pose_grace_s 是 Controller 的可调参数，必须有限且非负；设为 0 可关闭姿态误判宽限。它只处理短暂类别抖动，不修复实际中点偏移，也不补造丢失坐标。坐标噪声导致形状模糊时，仍按识别阈值拒识。

SPELL 播放或冷却时可提前准备下一次捏合；回到 IDLE 后，需要继续保持捏合约 0.2 秒，由新采样重新确认后开始下一笔，无需切换模式或重启程序。

摄像头入口现在会在捏合确认后继续等待起点停稳：保持在半径为画布宽度 0.008（1280 像素画布约 10 像素）的小范围内 0.12 秒后，光标才变绿并从当帧落笔。离开这个范围会重新计时，漂移过程不入轨，不事后删掉固定数量的首段点。参数位于 `interaction/camera_profile.py`，主程序与摄像头采集工具共用；仍需真人样本标定。底层 Controller 的 start_settle_s 默认 0，表示兼容旧调用方、不增加停稳等待。

FREE 模式下，手的左右位置控制拖尾和聚拢的色相：从左到右经过一圈色谱，速度继续独立控制强度。HSV 色相首尾环绕，最左和最右均接近红色。

free_control 模拟示例演示静止、不同手速、强度限幅、丢手和恢复的指令输出，仅该模拟示例无需第三方库。摄像头调试安装 `requirements-perception.txt`；图形联调另安装 `requirements-rendering.txt`。实现与参数说明见 [自由控光与握拳聚拢](docs/free-control.md)。

`demos.recognize_templates` 与 Controller 共用加载入口，合并基础模板和存在时的 custom.json，输出样本总数、逐个样本回代及直线、过短轨迹的检查。可通过 `--threshold 0.10` 调整接受距离；模板自身回代用于接线校验，不计作独立识别准确率。

`demos.draw_templates` 打开鼠标采集与识别窗口：按住左键绘制一笔，松开后点击“识别这一笔”（Ctrl+R）查看类别、接受 / 拒识和距离，测试时不会加入模板库；需要补充模板时再选择类别并保存（Ctrl+S）。默认追加到 data/templates/custom.json，自动加载已有样本，来源标记为 mouse；Esc 重画，不删除已保存模板。使用 Python 自带的 tkinter，本机已验证可用。详细操作和自定义画布参数见 [模板说明](data/templates/README.md)。

真实摄像头采集使用独立窗口，运行前退出占用摄像头的主程序：

```powershell
.\.venv\Scripts\python.exe -m demos.capture_camera_templates
```

先定位、捏合停稳、光标变绿后绘制，稳定张掌结束。窗口显示当前摄像头预览和处理后的完整笔迹；类别由人选择，预测结果不决定保存标签。Ctrl+S 将本笔加入 `data/templates/camera.json`，Ctrl+E 只存到 `outputs/camera-evaluation/` 作为独立测试，同一笔只能选一种用途；Esc 准备下一笔。保存的是完整轨迹坐标 JSON，预览图像不落盘。主程序启动时自动合并 builtin.json、custom.json 和 camera.json（后两者可选），新增模板后重启主程序生效。`--camera 1` 可选择其他设备，`--check` 仅检查配置和模板，不打开设备。

C01 接线示例可通过 `python -m demos.mock_pipeline` 运行，使用当前 `InteractionController` 和合成连续张掌输入触发 BURST，演示播放反馈、暂停和模式切换；旧 DemoController 已移除。窗口层将按键转换为 UserAction 后调用 handle_action，每轮主循环都应调用 tick。初始化时传入 B 的 get_effect_specs()，只启动已登记的效果；默认合并 builtin.json 和存在时的 custom.json，也可通过 templates 参数传入完整的兼容模板集合。新增样本保存后需重新创建 Controller 才会加载，reset_session 保留已加载快照。update、handle_action 和 tick 返回的指令由主程序按顺序交给 renderer.apply。

移动时光标或轨迹跟不上，可用 `python -m main.demo_recording --mode spell --latency-report outputs/tracking-latency-01.json` 记录输入率、模型耗时、C/B 耗时和软件样本延迟；按 Esc 结束后保存数字报告。测量范围及离线检查见 [跟随延迟排查](docs/tracking-latency.md)。

完整版本清单见 [requirements.txt](requirements.txt)，其中包含感知与渲染两份直接依赖清单及本次验证的间接依赖版本。OpenCV 由 `opencv-contrib-python` 提供。

## 目录和分工

```text
common/          三人共享的数据类型和模块协议
main/            主程序：键盘、A/C/B 调用、画面刷新、截图和资源关闭
perception/      A：摄像头、关键点、坐标、平滑、姿态、回放
interaction/     C：模式、状态机、轨迹识别和控制指令
rendering/       B：粒子、特效、动画和渲染
demos/           各模块独立演示及模拟联调
tests/           接口和异常流程测试
config/          待实际标定的配置
assets/          模型放置说明、图形素材规范
data/            样本格式及本地录制数据
outputs/         本地生成的作品（忽略提交）
docs/            接口、计划及原始项目文档
```

主链路：A 的 HandState → C 的 Controller → EffectCommand → B 的 Renderer；B 通过 RenderEvent 把完成、失败或取消反馈给 C。B 不依赖摄像头对象，C 不修改粒子内部数组。

## 开发前必读

- [C01 接口约定 v0.2](docs/interfaces.md)：字段、单位、无效值、键盘、反馈、截图和会话语义。
- [成员 C 数据结构速查](docs/c-data-structures.md)：公共类型、内部变量、保存位置、生命周期及待实现结构。
- [自由控光与握拳聚拢](docs/free-control.md)：速度响应、握拳确认、张掌释放、独立演示与测试。
- [C01 交付与评审表](docs/c01-review.md)：已完成的协议工作、A/B 待确认项和三方联调场景。
- [项目范围](docs/project-scope.md)：模块职责、数据与性能目标。
- [A 性能报告](docs/A_performance.md)：测量条件、软件延迟与持续负载结果。
- [A 模型配置](docs/A_model_setup.md)：模型路径、下载与校验。
- [协作约定](CONTRIBUTING.md)：分支、评审、接口变更。
- [样本格式](data/README.md)：录制、回放及训练/验证分离。
- 原始项目方案见 `docs/source/`。

优先完成食指跟随、速度联动、握拳聚拢和张掌释放；再接入圆→护盾、闪电→能量闪电、内收螺旋→守护神、S形→黑魔标记。语音及魔杖跟踪不属于本期完成条件。
