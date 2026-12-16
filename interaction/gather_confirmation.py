"""Fist recognition gate. Confidence is evidence, not finger-closure percentage."""

class GatherConfirmation:
    def __init__(self, confidence=.55, confirm_s=.12, release_s=.10, uncertain_s=.30):
        self.confidence, self.confirm_s = confidence, confirm_s
        self.release_s, self.uncertain_s = release_s, uncertain_s
        self.reset()

    def reset(self):
        self.active = False
        self.candidate_since = self.release_since = self.last_time = None
        self.uncertain_since = None
        self.release_gesture = None
        self.strength = 0.
        self.opened = False

    def update(self, hand):
        self.opened = False
        if (not hand.valid or hand.gesture is None or
                (self.last_time is not None and hand.timestamp-self.last_time >= .3)):
            self.reset()
        self.last_time = hand.timestamp
        if not hand.valid or hand.gesture is None:
            return False
        confident = hand.gesture_score >= self.confidence
        fist = confident and hand.gesture == 'Closed_Fist'
        released = confident and hand.gesture not in ('Closed_Fist', 'None', 'Unknown')
        if fist:
            self.release_since = self.uncertain_since = None
            self.release_gesture = None
            if self.candidate_since is None:
                self.candidate_since = hand.timestamp
            elapsed = hand.timestamp-self.candidate_since
            if elapsed >= self.confirm_s-1e-9:
                self.active = True
            # Gentle anticipation only after model evidence; full effect after confirmation.
            self.strength = 1. if self.active else .35 * min(1., elapsed/self.confirm_s)
        elif self.active:
            if released:
                self.uncertain_since = None
                if self.release_since is None or self.release_gesture != hand.gesture:
                    self.release_since = hand.timestamp
                    self.release_gesture = hand.gesture
                if hand.timestamp-self.release_since >= self.release_s-1e-9:
                    opened = hand.gesture == 'Open_Palm'
                    self.reset()
                    self.opened = opened
                    self.last_time = hand.timestamp
            else:
                self.release_since = None
                if self.uncertain_since is None:
                    self.uncertain_since = hand.timestamp
                if hand.timestamp-self.uncertain_since >= self.uncertain_s-1e-9:
                    self.reset()
                    self.last_time = hand.timestamp
        else:
            self.candidate_since = None
            self.strength = 0.
        return self.active
