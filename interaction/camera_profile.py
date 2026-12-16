"""主程序与真实摄像头模板采集共用的联调初值，仍需真人样本标定。"""

from common.contracts import InteractionTiming

CAMERA_TIMING = InteractionTiming(release_confirm_s=.2, lost_cancel_s=.5)
CAMERA_MATCH_DISTANCE = .12
CAMERA_MATCH_MARGIN = .015
CAMERA_TURN_MODE = "geometry"  # off 仅 $1，geometry 加入转角统计，dtw 再对齐转角序列
CAMERA_START_SETTLE_S = .12
CAMERA_START_RADIUS = .008
