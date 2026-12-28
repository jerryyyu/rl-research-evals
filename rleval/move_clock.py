"""A clock for the candidate, so that thinking longer is not a way to win. Used by chess_clock and duel_clock.

A game starts with BANK seconds and gains STEP at every decision in TIMED. An answer that takes more than the clock
holds is a fault, and the clock is then empty, not in debt. Only the referee's wait for an answer counts, not starting
the bot. A bot that crashes does not get a fresh clock.
"""


class MoveClock:
    BANK, STEP, TIMED = 0.0, 0.0, ()
    clock, deciding = 0.0, False

    def ask(self, kind: str, seat: int | None = None, **data):
        if kind not in self.TIMED:
            if kind == "new" and not self.deciding:  # a crashed bot is sent "new" again within its decision
                self.clock = self.BANK
            return super().ask(kind, seat, **data)
        self.clock += self.STEP
        self.deciding = True
        try:
            answered, answer = super().ask(kind, seat, **data)
        finally:
            self.deciding = False
        self.clock -= self.seconds[kind][-1]
        if self.clock >= 0:
            return answered, answer
        self.clock = 0.0
        if answered:
            self.fault(kind, "out of time")
        return False, None
