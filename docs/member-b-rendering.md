# 成员 B 实时粒子与图形特效

本提交面向 LingJingMotion 的 C01 v0.2 接口。将增量包解压到现有仓库根目录，使 `rendering`、`demos`、`tests` 和 `docs` 与仓库现有同名目录合并。从功能分支提交新增文件即可。接线约定见 [C01 接口约定](interfaces.md)。

## 无摄像头预览

在仓库根目录运行。已用 Windows Python 3.12 和 Pygame 2.6.1 核验。

```sh
python -m pip install -r requirements-rendering.txt
python -m demos.particle_preview
python -m unittest discover -s tests -v
```

| 操作 | 效果 |
| --- | --- |
| 移动鼠标、按住左键 | 发射光带、按移动速度改变流动、聚拢附近粒子 |
| `1` | 放射爆发与冲击环 |
| `2` | 蓝金护盾脉冲 |
| `3` | 闪电逐段点亮，末端爆发 |
| `4` | 银蓝鹿形汇聚，四肢循环跑动，向画面侧方移动 |
| `5` | 绿色骷髅与蛇形汇聚、呼吸式发光及消散 |
| `C`、`Space`、`S`、`Esc` | 清屏、暂停/恢复、保存 PNG 和同名 JSON、退出 |

鼠标预览属于 `SYNTHETIC`。首次使用数字键后 HUD 和截图 JSON 会标记人工触发。本入口用鼠标位置替代手部位置，输出文件写入仓库的 `outputs/`。

## 三人联调

- A 继续向 C 提供 `HandState`。B 只读取 C 发出的 `EffectCommand`。
- C 创建 Pygame 窗口和共享 `CanvasSpec`，用 `PygameRenderer(canvas, surface=screen)` 实例化正式渲染器。调用 `get_effect_specs()` 将效果、最长时间和目标素材键登记到控制器。可以沿用仓库 `demos/mock_pipeline.py` 的调用顺序。
- 每帧将上一轮 `renderer.poll_events()` 交给 `controller.tick()`，再将本轮命令按生成顺序交给 `renderer.apply(commands)`。调用 `renderer.update(dt)` 和 `renderer.draw(hud)` 后，由主入口调用 `pygame.display.flip()`。暂停时动画步长传 `0`。
- C 可通过 `hud_painter(surface, hud, stats)` 传入正式 HUD 布局。B 默认提供预览 HUD，并将本帧统计传给自定义布局。
- 保存时在本帧 `draw()` 后调用 `renderer.capture(path)` 和 `renderer.get_stats()`，由主入口写同名 JSON；`include_hud=True` 可保存显示层。退出时调用 `renderer.close()`，窗口由创建方负责关闭。
- `START/STOP/CLEAR` 共用一组递增编号。渲染端只对原始 START 返回一次 `FINISHED`、`CANCELLED` 或 `FAILED`。清屏保留编号，会话重开时 C 和 B 都调用 `reset_session()`。

| 指令效果 | 默认最长时长 | 默认目标键 |
| --- | ---: | --- |
| `FREE_LIGHT` | 持续 | 无 |
| `BURST` | 0.8 秒 | 无 |
| `SHIELD` | 1.8 秒 | `shield_rings` |
| `LIGHTNING` | 1.15 秒 | `lightning_bolt` |
| `PATRONUS` | 3.6 秒 | `deer_run` |
| `DARK_MARK` | 3.0 秒 | `skull_serpent` |

施法时让 `target_id=None` 即可选择默认造型。`position` 使用归一化坐标，`radius` 乘画布宽度，`0` 采用默认半径。自由控光的 `intensity` 改变发射密度和初速度，`attraction` 改变局部聚拢力度，`hue` 覆盖默认颜色。`FREE_LIGHT UPDATE` 的位置为 `None` 时，停止新发射并让已有拖尾自然消散。持续时间可用 `PygameRenderer(durations=...)` 调整，发射率、粒子上限、速度、吸引力等通过 `ParticleStyle` 调整。

## 素材与点云转换

默认轮廓在 `rendering/shapes.py` 程序绘制，无需下载素材。守护神内置十帧原创鹿形，身体、鹿角和四肢保持各自的点索引，相邻姿态间插值。黑魔标记使用原创简化骷髅与蛇形轮廓。

可选转换工具需要 Pillow。输入支持透明 PNG、透明 GIF、按文件名排序的 PNG 目录。先把图片对齐到同一画布和地面基准，序列文件名补零排序。GIF 保留解码后的每帧时长，PNG 序列使用 `--frame-ms`。离线转换按透明度取样并进行相邻帧一对一配对，生成运行时可加载的等量点云。外部素材导入后需预览步态与首尾衔接，并记录作者、来源和许可。

```sh
python -m pip install Pillow
python -m demos.convert_particle_target path/to/deer.gif deer-run.json --points 720
python -m demos.particle_preview --deer deer-run.json
```

正式渲染器通过 `targets={EffectId.PATRONUS: {"deer_run": Path("deer-run.json")}}` 替换同名默认素材，也可登记其他名称。黑魔标记预览对应 `--mark`。

## 验证记录

- 68 项自动测试通过，包括已有 63 项和新增 5 项。覆盖去重、无效素材、替换、清屏、自然结束、暂停步长、统计、两种截图层和 Windows 字体回退。系统字体读取失败时预览使用 Pygame 自带字体，中文显示取决于所用字体。
- 用仓库的 `MockPerceptionSource` 和 `DemoController` 接入真实渲染器，收到爆发 START 的 FINISHED 反馈。另用带不同帧时长的透明 GIF 验证转换及加载。
- 离屏 1280×720、1050 帧、固定模拟输入。本次运行约 257 FPS，p95 帧耗时 4.36 ms，平均 568 粒子，峰值 1688 粒子。可用下方命令复测。展示机的实际窗口帧率、摄像头到画面延迟及长时运行仍待三人联调实测。

```sh
python -m demos.particle_preview --benchmark 1050
```
