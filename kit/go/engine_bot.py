"""Go engines as opponents. Policies: gnugo:LEVEL:RANDOM_SHARE and kata:NETWORK:VISITS."""
import glob
import os
import random
import subprocess
from pathlib import Path

from go9 import BLACK, PASS, SIZE
from go_random_bot import random_move

HERE = Path(__file__).resolve().parent / "engines"
COLUMNS = "ABCDEFGHJ"
_ENGINES = {}


def vertex(move):
    return "pass" if move == PASS else f"{COLUMNS[move % SIZE]}{SIZE - move // SIZE}"


def point(text):
    text = text.strip().upper()
    if text in ("PASS", "RESIGN"):
        return PASS
    return (SIZE - int(text[1:])) * SIZE + COLUMNS.index(text[0])


class Gtp:
    def __init__(self, command):
        env = {**os.environ, "LD_LIBRARY_PATH": str(HERE / "lib")}
        self.proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, env=env, cwd="/tmp")
        self.ask("boardsize 9")

    def ask(self, command):
        self.proc.stdin.write(command + "\n")
        self.proc.stdin.flush()
        lines = []
        while (line := self.proc.stdout.readline()).strip() or not lines:
            if not line:
                raise RuntimeError("engine stopped")
            if line.strip():
                lines.append(line.strip())
        if not lines[0].startswith("="):
            raise RuntimeError(f"{command}: {lines[0]}")
        return lines[0][1:].strip()


class EngineBot:
    def __init__(self, policy, seed):
        kind, a, b = policy.split(":")
        self.rng, self.gnugo = random.Random(seed), kind == "gnugo"
        self.noise = float(b) if self.gnugo else 0.0
        if policy not in _ENGINES:
            _ENGINES[policy] = Gtp(
                [HERE / "gnugo", "--mode", "gtp", "--level", a, "--chinese-rules", "--positional-superko"] if self.gnugo else
                [HERE / "katago", "gtp", "-model", glob.glob(str(HERE / f"*{a}-*.bin.gz"))[0], "-config", HERE.parent / "katago.cfg",
                 "-override-config", f"maxVisits={b}"])
        self.engine = _ENGINES[policy]
        self.reset()
        if self.gnugo:
            self.engine.ask(f"set_random_seed {seed % 10**6}")

    def reset(self):
        self.engine.ask("clear_board")
        self.engine.ask("komi 7")
        self.held = []  # the moves on the engine's own board

    def sync(self, moves):
        if moves[:len(self.held)] != self.held:
            self.reset()
        for i, move in enumerate(moves[len(self.held):], len(self.held)):
            self.engine.ask(f"play {'bw'[i % 2]} {vertex(move)}")
        self.held = moves[:]

    def ask_move(self, game, command):
        move = point(self.engine.ask(f"{command} {'b' if game.to_play == BLACK else 'w'}"))
        self.held = self.held + [move]  # the engine has played it on its own board
        return move

    def choose(self, game):
        if self.rng.random() < self.noise:
            return random_move(game, self.rng)
        self.sync(game.moves)
        move = self.ask_move(game, "genmove")
        if move == PASS and self.gnugo:  # it leaves dead stones; the referee counts them as alive
            self.reset()
            self.sync(game.moves)
            move = self.ask_move(game, "kgs-genmove_cleanup")
        return move


def make_bot(policy, seed=0):
    return EngineBot(policy, seed)
