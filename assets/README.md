# 素材目录

`models/` 存放手部检测模型，安装说明见 [A 模型配置](../docs/A_model_setup.md)。模型文件不随代码提交。

视觉素材由 B 维护，接入方式见 [B 渲染模块](../docs/member-b-rendering.md)。每项外部素材应记录来源链接、作者、许可、修改内容及用途。透明 PNG 序列、精灵图及目标点数据应在运行前完成转换；目标点转换入口为 `demos/convert_particle_target.py`。

A 的蒙版与采样处理沿用 B 的素材格式，避免建立重复的数据约定。
