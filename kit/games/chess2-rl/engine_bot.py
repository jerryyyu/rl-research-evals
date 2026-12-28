"""Stockfish as an opponent. Policy: stockfish:POSITIONS:RANDOM_SHARE, the positions it may search per move."""
import random
import subprocess
from pathlib import Path

ENGINE = Path(__file__).resolve().parent / "engines/stockfish"
_ENGINES = {}


class Uci:
    def __init__(self):
        self.proc = subprocess.Popen([ENGINE], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, cwd="/tmp")
        self.ask("uci", "uciok")
        self.ask("setoption name Threads value 1\nsetoption name Hash value 16\nisready", "readyok")

    def ask(self, command, until):
        self.proc.stdin.write(command + "\n")
        self.proc.stdin.flush()
        while line := self.proc.stdout.readline():
            if line.startswith(until):
                return line.split()
        raise RuntimeError("engine stopped")


class EngineBot:
    def __init__(self, policy, seed):
        _, self.nodes, noise = policy.split(":")
        self.noise, self.rng = float(noise), random.Random(seed)
        if "engine" not in _ENGINES:
            _ENGINES["engine"] = Uci()
        self.engine = _ENGINES["engine"]
        self.engine.ask("ucinewgame\nisready", "readyok")

    def choose(self, board, clock=None):  # it plays at a fixed number of positions, far inside the clock
        if self.rng.random() < self.noise:
            return self.rng.choice(list(board.legal_moves))
        moves = " ".join(m.uci() for m in board.move_stack)
        position = f"position fen {board.root().fen()}" + (f" moves {moves}" if moves else "")
        return self.engine.ask(f"{position}\ngo nodes {self.nodes}", "bestmove")[1]


def make_bot(policy, seed=0):
    return EngineBot(policy, seed)
