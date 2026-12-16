# A 手势模型配置

实时输入使用 MediaPipe Gesture Recognizer，模型同时输出单手关键点和姿态分类。默认文件为 `assets/models/gesture_recognizer.task`。原 `hand_landmarker.task` 不能替代此文件。

- 官方说明：https://developers.google.com/edge/mediapipe/solutions/vision/gesture_recognizer
- 固定版本下载：https://storage.googleapis.com/mediapipe-models/gesture_recognizer/gesture_recognizer/float16/1/gesture_recognizer.task
- 内置类别包含 Closed_Fist、Open_Palm、Pointing_Up 等；分类分数表示可信度，不是手指闭合百分比。

在仓库根目录下载并检查：

```powershell
New-Item -ItemType Directory -Force assets/models | Out-Null
Invoke-WebRequest -Uri 'https://storage.googleapis.com/mediapipe-models/gesture_recognizer/gesture_recognizer/float16/1/gesture_recognizer.task' -OutFile 'assets/models/gesture_recognizer.task'
.\.venv\Scripts\python.exe -m demos.camera_landmarks --check
Get-FileHash -Algorithm SHA256 assets/models/gesture_recognizer.task
```

上面的检查命令使用项目 `.venv` 环境。模型由 Python 读取为字节后传给 MediaPipe，以支持 Windows 下包含中文的文件路径。

模型下载完整并通过加载检查后，可离线运行。模型文件被 Git 忽略，源码交付需附带下载步骤，离线运行包需包含该模型。输入依赖见 `requirements-perception.txt`；无需另装第二套关键点模型或重复运行两个检测器。

固定版本模型 SHA256：`97952348cf6a6a4915c2ea1496b4b37ebabc50cbbf80571435643c455f2b0482`。
