"""One side's bots, in their own process, importing only that side's source tree.

The referee writes pickled requests to stdin and reads JSON lines from stdout. Data only ever
comes back as JSON: the referee never unpickles anything a submission wrote.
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
    bots = {}
    print(json.dumps({"ready": True}), file=out, flush=True)
    while head := stdin.read(4):
        request = pickle.loads(stdin.read(struct.unpack("<I", head)[0]))
        kind, seat = request["kind"], request["seat"]
        try:
            if kind == "new":
                bots = {s: make(policy, seed=request["seeds"][s]) for s in request["seeds"]}
                reply = None
            elif kind == "observe":
                hook = getattr(bots[seat], "observe_public", None)
                reply = hook(request["round"]) if hook else None
                reply = None
            elif kind == "declare":
                reply = bots[seat].decide_declare(request["round"], seat, final=request["final"])
            else:
                reply = getattr(bots[seat], f"decide_{kind}")(request["round"], seat)
            answer = {"ok": True, "cards": list(reply) if reply else None}
        except Exception as exc:  # the referee counts it as a fault and plays on
            answer = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
        print(json.dumps(answer), file=out, flush=True)


if __name__ == "__main__":
    main()
