"""Run with python -m demos.free_control; synthetic data, no camera/window."""

from common.contracts import HandState, Pose
from interaction.controller import InteractionController


def main() -> None:
    controller = InteractionController()
    # label, speed, pinch_ratio; None denotes a newly sampled lost hand.
    cases = [
        ("stationary", 0.0, 0.8),
        ("slow", 0.25, 0.65),
        ("middle", 0.5, 0.5),
        ("full", 1.0, 0.2),
        ("clamped", 2.0, 0.0),
        ("lost", None, None),
        ("recovered", 0.0, 0.5),
    ]
    print("SYNTHETIC FREE CONTROL / S-CURVE / NO VISUAL OUTPUT")
    print("case        intensity  attraction  position      phase   event_id")
    for index, (label, speed, pinch_ratio) in enumerate(cases):
        timestamp = index / 10
        if speed is None:
            hand = HandState(timestamp=timestamp, valid=False)
        else:
            hand = HandState(
                timestamp=timestamp, valid=True,
                position=(0.4, 0.5), pinch_position=(0.42, 0.45),
                velocity=(speed, 0.0), speed=speed,
                pinch_ratio=pinch_ratio, openness=0.5, pose=Pose.OTHER,
            )
        command, = controller.update(hand)
        print(f"{label:<11} {command.intensity:>9.4f}  {command.attraction:>10.4f}  "
              f"{str(command.position):<12}  {command.phase.value:<6}  {command.event_id}")


if __name__ == "__main__":
    main()
