"""自由控光的纯映射函数：不保存历史，不判断模式或触发一次性效果。"""

from math import isfinite

from common.contracts import EffectCommand, EffectId, HandState, Phase


def _require_finite(value: float, name: str) -> None:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not isfinite(value)):
        raise ValueError(f"{name} must be a finite number")


def _validate_range(low: float, high: float) -> None:
    _require_finite(low, "low")
    _require_finite(high, "high")
    if high <= low or not isfinite(high - low):
        raise ValueError("high - low must be finite and positive")


def normalize01(value: float, low: float, high: float) -> float:
    """把固定范围映射为 [0, 1]；超出范围时截断，非法参数报错。"""
    _require_finite(value, "value")
    _validate_range(low, high)
    if value <= low:
        return 0.0
    if value >= high:
        return 1.0
    return (value - low) / (high - low)


def smoothstep(u: float) -> float:
    """S 形响应 3u² - 2u³；输入超出 [0, 1] 时先截断。"""
    u = normalize01(u, 0.0, 1.0)
    # 最后再截断一次，避免浮点舍入让结果略微超出公共接口范围。
    return max(0.0, min(1.0, u * u * (3.0 - 2.0 * u)))


def map_free_light(
    hand: HandState,
    speed_reference: float = 1.0,
) -> EffectCommand:
    """把位置、速度和水平色相转换为 FREE_LIGHT/UPDATE。

    speed_reference 是满强度参考速度（画布宽度/秒）。
    hue 使用 A 已平滑的食指尖横坐标 [0,1]，从左到右经过一圈色谱。
    握拳聚拢由控制器确认，颜色不参与姿态或录制判断。
    模式、暂停、时间戳去重由调用方处理；本函数不分配 event_id。
    """
    # 即使当前没有手，也及时报告错误配置，避免问题被无效帧隐藏。
    _validate_range(0.0, speed_reference)

    if not hand.valid:
        return EffectCommand(EffectId.FREE_LIGHT, Phase.UPDATE)

    speed_unit = normalize01(hand.speed, 0.0, speed_reference)
    return EffectCommand(
        effect_id=EffectId.FREE_LIGHT,
        phase=Phase.UPDATE,
        position=hand.position,
        intensity=smoothstep(speed_unit),
        attraction=0.0,
        hue=hand.position[0],
    )
