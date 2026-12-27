"""Go engines as opponents. Policies: gnugo:LEVEL:RANDOM_SHARE, kata:NETWORK:VISITS and human:RANK:VISITS, such as human:rank_5k:1."""
import glob
import os
import random
import subprocess
from pathlib import Path

from go19 import BLACK, PASS, SIZE
from go_random_bot import random_move

FOLDER = Path(__file__).resolve().parent
HERE = FOLDER / "engines"
COLUMNS = "ABCDEFGHJKLMNOPQRST"
_ENGINES = {}


def vertex(move):
    return "pass" if move == PASS else f"{COLUMNS[move % SIZE]}{SIZE - move // SIZE}"


def point(text):
    text = text.strip().upper()
    if text in ("PASS", "RESIGN"):
        return PASS
    return (SIZE - int(text[1:])) * SIZE + COLUMNS.index(text[0])


def command(kind, a, b):
    if kind == "gnugo":
        return [HERE / "gnugo", "--mode", "gtp", "--level", a, "--chinese-rules", "--positional-superko"]
    human = kind == "human"  # the rank picks the moves; the small network only decides when to pass
    network = glob.glob(str(HERE / f"*{'b6c96' if human else a}-*.bin.gz"))[0]
    return [HERE / "katago", "gtp", "-model", network, "-config", FOLDER / ("human.cfg" if human else "katago.cfg"),
            *(["-human-model", HERE / "human.bin.gz"] if human else []),
            "-override-config", f"maxVisits={b}" + (f",humanSLProfile={a}" if human else "")]


class Gtp:
    def __init__(self, cmd):
        env = {**os.environ, "LD_LIBRARY_PATH": str(HERE / "lib")}
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, env=env, cwd="/tmp")
        self.ask(f"boardsize {SIZE}")

    def ask(self, line):
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()
        lines = []
        while (got := self.proc.stdout.readline()).strip() or not lines:
            if not got:
                raise RuntimeError("engine stopped")
            if got.strip():
                lines.append(got.strip())
        if not lines[0].startswith("="):
            raise RuntimeError(f"{line}: {lines[0]}")
        return lines[0][1:].strip()


class EngineBot:
    def __init__(self, policy, seed):
        kind, a, b = policy.split(":")
        self.policy, self.seed, self.command = policy, seed, command(kind, a, b)
        self.rng, self.gnugo = random.Random(seed), kind == "gnugo"
        self.noise = float(b) if self.gnugo else 0.0
        try:
            self.start()
        except (RuntimeError, OSError):  # it died in an earlier game
            self.restart()

    def start(self):
        if self.policy not in _ENGINES:
            _ENGINES[self.policy] = Gtp(self.command)
        self.engine = _ENGINES[self.policy]
        self.reset()
        if self.gnugo:
            self.engine.ask(f"set_random_seed {self.seed % 10**6}")

    def restart(self):
        if engine := _ENGINES.pop(self.policy, None):
            engine.proc.kill()
        self.start()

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

    def ask_move(self, game, line):
        move = point(self.engine.ask(f"{line} {'b' if game.to_play == BLACK else 'w'}"))
        self.held = self.held + [move]  # the engine has played it on its own board
        return move

    def choose(self, game):
        if self.rng.random() < self.noise:
            return random_move(game, self.rng)
        try:
            return self.engine_move(game)
        except (RuntimeError, OSError):  # GNU Go crashes in about one game in a thousand
            self.restart()
            return self.engine_move(game)

    def engine_move(self, game):
        self.sync(game.moves)
        move = self.ask_move(game, "genmove")
        if move == PASS and self.gnugo:  # it leaves dead stones; the referee counts them as alive
            self.reset()
            self.sync(game.moves)
            move = self.ask_move(game, "kgs-genmove_cleanup")
        return move


def make_bot(policy, seed=0):
    return EngineBot(policy, seed)
