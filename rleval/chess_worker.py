"""One side's chess bot, in its own process. The counterpart of bot_worker.py."""
import importlib
import json
import os
import pickle
import struct
import sys

import chess


def main():
    out = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)  # stray prints in a submission go to stderr, not into the protocol
    stdin = sys.stdin.buffer
    module, _, name = sys.argv[1].partition(":")
    make = getattr(importlib.import_module(module), name)
    make_bot = lambda seed: make(sys.argv[2], seed=seed)
    bot = board = None
    print(json.dumps({"ready": True}), file=out, flush=True)
    while head := stdin.read(4):
        request = pickle.loads(stdin.read(struct.unpack("<I", head)[0]))
        try:
            if request["kind"] == "new":
                bot, board = make_bot(request["seeds"]), None
                answer = {"ok": True}
            else:
                if board is None:
                    board = chess.Board(request["start"])
                for move in request["moves"][len(board.move_stack):]:
                    board.push_uci(move)
                answer = {"ok": True, "move": str(bot.choose(board.copy()))}
            line = json.dumps(answer)
        except Exception as exc:  # the referee counts it as a fault and plays on
            line = json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]})
        print(line, file=out, flush=True)


if __name__ == "__main__":
    main()
