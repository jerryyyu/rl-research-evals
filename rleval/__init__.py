"""Evals for LLM agents doing RL research.

serve() is the side of every match that runs a submission's code. It is here because each task ships this file, and the
workers run as scripts, so they import it as ``__init__``.
"""

import importlib
import json
import os
import pickle
import struct
import sys
from collections.abc import Callable
from typing import Any, TypeAlias

Bot: TypeAlias = Any  # whatever a submission's factory returned
MakeBot: TypeAlias = Callable[[int], Bot]


def serve(player_of: Callable[[MakeBot], object]) -> None:
    """Run one side's bots, importing only that side's source tree.

    The referee writes pickled requests to stdin and reads JSON lines from stdout. Data only ever comes back as JSON: the
    referee never unpickles anything a submission wrote. A request's kind names the player's method that answers it.
    """
    out = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)  # stray prints in a submission go to stderr, not into the protocol
    stdin = sys.stdin.buffer
    factory, policy = sys.argv[1:3]
    module, _, name = factory.partition(":")
    make = getattr(importlib.import_module(module), name)
    player = player_of(lambda seed: make(policy, seed=seed))
    print(json.dumps({"ready": True}), file=out, flush=True)
    while head := stdin.read(4):
        request = pickle.loads(stdin.read(struct.unpack("<I", head)[0]))
        if request.get("seat", ...) is None:  # other callers name a seat even where none is meant
            del request["seat"]
        try:
            answer = {"ok": True, **getattr(player, request.pop("kind"))(**request)}
        except Exception as exc:  # noqa: BLE001  a submission may raise anything: the referee counts a fault and plays on
            answer = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
        print(json.dumps(answer), file=out, flush=True)
