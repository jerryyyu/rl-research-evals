"""One side's 19x19 Go bot, in its own process: go_worker.py on the rules in go19.py."""

import sys

import go19

sys.modules["go9"] = go19  # go_worker and go_random_bot import their rules under this name
from __init__ import serve  # noqa: E402
from go_worker import Player  # noqa: E402

if __name__ == "__main__":
    serve(Player)
