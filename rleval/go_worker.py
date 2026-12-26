"""One side's Go bot, in its own process. The counterpart of bot_worker.py."""
import importlib
import json
import os
import pickle
import struct
import sys

from go9 import Game  # the referee's rules, from this file's folder


def main():
    out = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)  # stray prints in a submission go to stderr, not into the protocol
    stdin = sys.stdin.buffer
    module, _, name = sys.argv[1].partition(":")
    make = getattr(importlib.import_module(module), name)
    make_bot = lambda seed: make(sys.argv[2], seed=seed)
    bot = game = None
    print(json.dumps({"ready": True}), file=out, flush=True)
    while head := stdin.read(4):
        request = pickle.loads(stdin.read(struct.unpack("<I", head)[0]))
        try:
            if request["kind"] == "new":
                bot, game = make_bot(request["seeds"]), Game()
                answer = {"ok": True}
            else:
                for move in request["moves"][len(game.moves):]:
                    game.play(move)
                answer = {"ok": True, "move": int(bot.choose(game.copy()))}
            line = json.dumps(answer)
        except Exception as exc:  # the referee counts it as a fault and plays on
            line = json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]})
        print(line, file=out, flush=True)


if __name__ == "__main__":
    main()
