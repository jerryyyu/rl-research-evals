"""One side's Catan bots, in their own process. The counterpart of bot_worker.py.

History arrives as the events since the seat's last decision, so a long game stays cheap to send.
"""
import importlib
import json
import os
import pickle
import struct
import sys


def main():
    out = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)  # stray prints in a submission go to stderr, not into the protocol
    stdin = sys.stdin.buffer
    module, _, name = sys.argv[1].partition(":")
    policy = sys.argv[2]
    make = getattr(importlib.import_module(module), name)
    bots, events = {}, {}
    print(json.dumps({"ready": True}), file=out, flush=True)
    while head := stdin.read(4):
        request = pickle.loads(stdin.read(struct.unpack("<I", head)[0]))
        try:
            if request["kind"] == "new":
                bots = {s: make(policy, seed=seed) for s, seed in request["seeds"].items()}
                events = {s: [] for s in bots}
                answer = {"ok": True}
            else:
                seat, view = request["seat"], request["view"]
                events[seat] += request["events"]
                if getattr(bots[seat], "needs_history", True):
                    object.__setattr__(view, "events", tuple(events[seat]))
                answer = {"ok": True, "action": bots[seat].choose(view, seat)}
            line = json.dumps(answer)
        except Exception as exc:  # the referee counts it as a fault and plays on
            line = json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]})
        print(line, file=out, flush=True)


if __name__ == "__main__":
    main()
