"""C01 protocol demo on a virtual clock; no camera, real keyboard or window."""

from dataclasses import replace

from common.contracts import (
    HudState, InputKind, InteractionTiming, UserAction,
)
from interaction.controller import InteractionController
from perception.mock import MockPerceptionSource, sample_states
from rendering.console_renderer import ConsoleRenderer


def main() -> None:
    renderer = ConsoleRenderer()
    timing = InteractionTiming()
    controller = InteractionController(timing, effect_specs=renderer.get_effect_specs())
    samples = sample_states()
    open_hand = samples[-1]
    # 连续张掌触发真实的姿态确认流程；不人工注入 START 指令。
    samples.extend(replace(open_hand, timestamp=index / 10) for index in range(5, 13))
    # None consumes a polling step, not a fabricated camera frame.
    source = MockPerceptionSource([*samples, *([None] * 21)])
    previous = 0.0
    was_paused = False
    step = 0
    print("SYNTHETIC INPUT / VIRTUAL CLOCK / NO VISUAL OUTPUT")
    try:
        while True:
            now = round(step / 10, 1)
            try:
                hand = source.read()
            except EOFError:
                print("EOF: scripted input ended")
                break
            events = renderer.poll_events()
            for event in events:
                print(f"FEEDBACK {event.kind.value}: START id={event.source_event_id}")
            commands = []
            if step == 18:
                commands += controller.handle_action(UserAction.TOGGLE_MODE)
            if step in (8, 10):
                commands += controller.handle_action(UserAction.TOGGLE_PAUSE)
            if hand is not None:
                commands += controller.update(hand)
            commands += controller.tick(now, events)
            renderer.apply(commands)
            paused = controller.snapshot().paused
            dt = min(now - previous, timing.max_animation_dt_s)
            renderer.update(0.0 if paused or paused != was_paused else dt)
            renderer.draw(HudState(
                controller=controller.snapshot(), input_kind=InputKind.SYNTHETIC,
                manual_trigger=False,
            ))
            previous, was_paused = now, paused
            step += 1
    finally:
        source.close()
        renderer.close()


if __name__ == "__main__":
    main()
