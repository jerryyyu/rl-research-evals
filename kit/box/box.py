"""Runs on the Fly machine. The laptop script calls it; you should not need to.

setup | standard MODEL GAME/TASK [papers] | run MODEL HOURS BUDGET GAME/TASK EFFORT [papers] | grade NAME SEED DEALS|standard | anchor GAME/TASK SEED DEALS | restore NAME | status
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from functools import partial
from pathlib import Path
from typing import IO, Any, NotRequired, Protocol, TextIO, TypeAlias, TypedDict

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agy_agent as agy
import codex_agent as codex

KIT, SRV = Path("/opt/kit"), Path("/srv")
GAMES, OUT, STATE = KIT / "games", SRV / "out", SRV / "state.json"
REFEREE = ("__init__", "duel", "paired")  # what every game needs; game.json names the rest
KEEP = Path("/keep")  # a volume: it survives the machine stopping, which wipes everything else
SEEDS, UPLOAD = Path("/root/seeds"), Path("/root/restore.tar.gz")
IDLE = 3600  # seconds the machine stays on after its last job
CLOCK = Path("/opt/rl-clock/clock.py")  # outside the kit, which the agent cannot see
LIBRARY = KIT / "private/papers.jsonl.gz"
PAPERS = """
## Research papers

`papers/` holds reinforcement-learning and game-playing research papers as plain text, for you to use as you
see fit. `papers/index.tsv` lists each one's file, year and title, and `papers/abstracts.txt` holds the
abstracts. There are too many to read: search them. Papers about this game were taken out.
"""
CLAUDE_VERSION = "2.1.358"
UID = 1500
STANDARD = json.loads(
    (Path(__file__).resolve().parent / "standard.json").read_text()
)  # the rules every compared run follows
EFFORTS = ("low", "medium", "high", "xhigh", "max")
WORKED = ("finished", "time up", "budget spent")  # how a run ends if the agent worked
SAVED = (
    "run.json",
    "CLAIM.json",
    "side.json",
    "changes.diff",
    "agent.jsonl",
    "bot.tar.gz",
)  # what grading needs of a run


Score: TypeAlias = dict[str, Any]  # score.json, or a part of it


class Task(TypedDict):
    """A task in game.json. A task has a baseline, a ladder, or both. Its paths are in the game's folder."""

    start: str
    baseline: NotRequired[str]
    ladder: NotRequired[str]  # a folder of opponents
    ratings: NotRequired[str]  # the ladder's known ratings
    unseen: NotRequired[str]
    only: NotRequired[str]  # the one folder of the agent's that is graded
    answers: NotRequired[str]
    reference: NotRequired[float]
    claim: NotRequired[str]
    args: NotRequired[list[str]]
    test_args: NotRequired[list[str]]
    equal_time: NotRequired[bool]
    anchor: NotRequired[bool]


class Game(TypedDict):
    referee: str
    count: str
    files: list[str]
    tasks: dict[str, Task]
    measured: NotRequired[bool]
    tree: NotRequired[str]
    build: NotRequired[list[str]]
    setup: NotRequired[str]
    copy: NotRequired[dict[str, str]]
    check: NotRequired[int]
    test: NotRequired[dict[str, Any]]


class Meter(Protocol):
    def look(self) -> Meter: ...
    def cost(self) -> float: ...
    def tokens(self) -> dict[str, int]: ...


class Cli(Protocol):
    """What codex_agent and agy_agent offer."""

    @property
    def NAME(self) -> str: ...
    @property
    def VERSION(self) -> str: ...

    def mine(self, model: str) -> bool: ...
    def check(self, model: str, effort: str) -> None: ...
    def kind(self) -> str: ...
    def hosts(self) -> str: ...
    def env(self) -> dict[str, str]: ...
    def known(self) -> list[bytes]: ...
    def lend(self, home: Path, owned: Callable[[Path], object]) -> None: ...
    def take_back(self, home: Path) -> None: ...
    def scrub(self, folders: Iterable[Path], known: set[bytes]) -> list[str]: ...
    def command(self, model: str, effort: str, prompt: str, clock: str, thread: str | None) -> list[str]: ...
    def thread(self, log: Path) -> str | None: ...
    def report(self, log: Path, model: str, effort: str) -> dict[str, object]: ...
    def last_words(self, log: Path) -> str: ...
    def Meter(self, model: str, log: Path, home: Path) -> Meter: ...  # a class


def other(model: str) -> Cli | None:
    """What runs this model, if it isn't Claude Code."""
    clis: tuple[Cli, ...] = (codex, agy)
    return next((cli for cli in clis if cli.mine(model)), None)


def read(path: Path) -> Any:  # noqa: ANN401  any JSON value
    return json.loads(path.read_text())


def write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=1))


def lines(path: Path) -> list[Any]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def load(task: str) -> tuple[Path, Game, Task]:
    """The game's folder, its settings and the task's settings, for a name like go/scratch."""
    name, _, kind = task.partition("/")
    folder = GAMES / name
    game: Game = read(folder / "game.json")
    return folder, game, game["tasks"][kind]


def offered() -> list[str]:
    """Every task whose files are here."""
    names = [f"{p.parent.name}/{t}" for p in sorted(GAMES.glob("*/game.json")) for t in read(p)["tasks"]]
    return [n for n in names if (load(n)[0] / load(n)[2]["start"] / "TASK.md").exists()]


def sh(cmd: str | Sequence[str | Path], cwd: Path | None = None) -> None:
    print("+", cmd if isinstance(cmd, str) else " ".join(map(str, cmd)), flush=True)
    subprocess.run(cmd, shell=isinstance(cmd, str), check=True, cwd=cwd)


def module(name: str, *args: object) -> Any:  # noqa: ANN401  any JSON value
    """What one of rleval's modules prints."""
    cmd = [sys.executable, "-m", f"rleval.{name}", *map(str, args)]
    return json.loads(subprocess.run(cmd, cwd=KIT, check=True, capture_output=True, text=True).stdout)


def state(**kw: object) -> None:
    old: dict[str, object] = read(STATE) if STATE.exists() else {}
    new = STATE.with_suffix(".new")
    write(new, {**old, **kw})
    new.replace(STATE)  # so status never reads half a file


def check_volume() -> None:
    if not os.path.ismount(KEEP):
        raise SystemExit(
            "No volume at /keep, so results would be lost when the machine stops. Make the machine with up."
        )
    KEEP.chmod(0o700)  # finished runs are not for agents or bots to read


def keep() -> None:
    """Copy every run's results to the volume. A failure is reported, not raised: the run itself is still good."""
    if not KEEP.is_dir():
        return

    def copy(source: str, target: str) -> None:
        a, b = os.stat(source), os.stat(target) if os.path.exists(target) else None
        if not b or (a.st_size, int(a.st_mtime)) != (b.st_size, int(b.st_mtime)):
            shutil.copy2(source, target)

    try:
        shutil.copytree(OUT, KEEP / "out", copy_function=copy, dirs_exist_ok=True)
        state(kept=time.strftime("%FT%TZ", time.gmtime()), keep_error=None)
    except (OSError, shutil.Error) as exc:
        print("could not copy to /keep:", exc, flush=True)
        state(keep_error=str(exc)[:300])


def rest() -> None:
    """Let keeper.sh stop the machine once it has been idle for a while."""
    (SRV / "stop-at").write_text(str(int(time.time()) + IDLE))


def compile_bot(server: Path) -> None:
    sh([sys.executable, "setup.py", "-q", "build_ext", "--inplace"], cwd=server)


def unpack(tar: Path, dest: Path) -> None:
    dest.mkdir(parents=True)
    with tarfile.open(tar) as t:
        t.extractall(dest, filter="data")


def setup(*only: str) -> None:
    """Prepare the machine, for the named games or for all of them."""
    if not os.environ.get("BOX_TEST"):
        install()
    OUT.mkdir(parents=True, exist_ok=True)
    CLOCK.parent.mkdir(exist_ok=True)
    shutil.copy2(KIT / "rleval/clock.py", CLOCK)
    CLOCK.chmod(0o644)
    shutil.copy2(Path(__file__).resolve().parent / "agy_hook.py", CLOCK.parent)
    if (KIT / "private/games").exists():
        add_private_games()
    games = {n.split("/")[0] for n in offered()}
    if missing := set(only) - games:
        raise SystemExit(f"No such game here: {', '.join(sorted(missing))}. There are {', '.join(sorted(games))}.")
    wanted = set(only) or games
    for name in sorted(wanted):
        try:
            mark(name)
            setup_game(name)
        except (subprocess.CalledProcessError, RuntimeError) as exc:
            print(f"{name.upper()} IS OFF, other games still work: {exc}", flush=True)
            shutil.rmtree(GAMES / name)
    for name in games - wanted:
        shutil.rmtree(GAMES / name, ignore_errors=True)
    if not offered():
        raise SystemExit("No task is ready.")
    sh(["claude", "--version"])
    show = "import torch; print('torch', torch.__version__, 'cpus', torch.get_num_threads())"
    sh([sys.executable, "-c", show], cwd=KIT)
    state(phase="ready")


def install() -> None:
    check_volume()
    sh("apt-get update -qq && apt-get install -y -qq iproute2 procps nodejs npm ripgrep >/dev/null")
    pip = [sys.executable, "-m", "pip", "install", "-q"]
    sh([*pip, "numpy", "cython", "setuptools"])
    sh([*pip, "torch", "--index-url", "https://download.pytorch.org/whl/cpu"])
    sh(["npm", "install", "-g", "--silent", f"@anthropic-ai/claude-code@{CLAUDE_VERSION}"])
    sh(["useradd", "-m", "-u", str(UID), "agent"])


def add_private_games() -> None:
    """Starters and opponents that are not in the public repository."""
    (KIT / "private").chmod(0o700)  # it stays here, and a bot being graded can read the kit's other folders
    shutil.copytree(KIT / "private/games", GAMES, dirs_exist_ok=True)
    for tar in GAMES.glob("*/trees.tar.gz"):
        with tarfile.open(tar) as t:
            t.extractall(
                tar.parent, filter="data"
            )  # may hold hidden answers, which setup_game locks before any bot runs
        tar.unlink()


def mark(name: str) -> None:
    """Fingerprint a game's referee, starters and opponents, before setup builds anything. Scores with the same one are
    comparable."""
    path = SRV / "graders.json"
    marks: dict[str, str] = read(path) if path.exists() else {}
    if name in marks:  # setup was run again: the folder now holds built files
        return
    folder = GAMES / name
    game: Game = read(folder / "game.json")
    files = {f"rleval/{f}.py": KIT / f"rleval/{f}.py" for f in (*REFEREE, *game["files"])}
    files |= {str(p.relative_to(folder)): p for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    total = hashlib.sha256()
    for rel, p in sorted(files.items()):
        total.update(f"{rel} {hashlib.sha256(p.read_bytes()).hexdigest()}\n".encode())
    write(path, {**marks, name: total.hexdigest()[:12]})


def follows(hours: float | str, budget: float | str, effort: str) -> str | None:
    """The name of the standard these run settings follow, or None."""
    rules = tuple(STANDARD[k] for k in ("hours", "budget_usd", "effort", "cpus"))
    return STANDARD["name"] if (float(hours), float(budget), effort, os.cpu_count()) == rules else None


def setup_game(name: str) -> None:
    folder = GAMES / name
    game: Game = read(folder / "game.json")
    tasks = game["tasks"].values()
    for source, target in game.get("copy", {}).items():
        shutil.copy2(KIT / source, folder / target)
    for task in tasks:  # agents get the same referee that grades them
        referee = folder / task["start"] / "rleval"
        shutil.rmtree(referee, ignore_errors=True)
        referee.mkdir()
        for file in (*REFEREE, *game["files"]):
            shutil.copy2(KIT / f"rleval/{file}.py", referee)
    for tree in game.get("build", []):
        compile_bot(folder / tree)
    if "setup" in game:
        sh(["bash", folder / game["setup"]])
    if game.get("measured"):
        for task in tasks:
            check_measured(folder, game, task)
    else:
        check_rivals(folder, game)


def check_rivals(folder: Path, game: Game) -> None:
    """Every opponent must start and play on this machine."""
    rivals = {side for task in game["tasks"].values() for side in opponents(folder, task)}
    checks: list[tuple[Path, Path, subprocess.Popen[bytes]]] = []
    for side in sorted(rivals):
        out = Path(f"/tmp/check-{uuid.uuid4().hex}.jsonl")
        checks.append((side, out, subprocess.Popen(referee_command(folder, game, side, side, 1, 1, 1, out), cwd=KIT)))
    for side, out, proc in checks:
        proc.wait()
        if proc.returncode or read(out)["faults"]["baseline"] > 5:
            raise RuntimeError(f"{side.stem} does not play properly here")


def opponents(folder: Path, task: Task) -> list[Path]:
    """The ladder, weakest first, or else the baseline."""
    return sorted((folder / task["ladder"]).glob("*.json")) if "ladder" in task else [baseline_of(folder, task)]


def baseline_of(folder: Path, task: Task) -> Path:
    if "baseline" not in task:
        raise KeyError("baseline")
    return folder / task["baseline"]


def check_measured(folder: Path, game: Game, settings: Task) -> None:
    """The starting files must pass their own test here. Hidden answers become readable by root alone."""
    if "answers" in settings:
        (folder / settings["answers"]).chmod(0o600)
    out = Path(f"/tmp/check-{uuid.uuid4().hex}")
    start = folder / settings["start"] / "side.json"
    extra = options(folder, settings)
    sh(
        referee_command(folder, game, baseline_of(folder, settings), start, 1, game.get("check", 1), 1, out, extra),
        cwd=KIT,
    )
    result = summarize(folder, game, settings, out)
    if not result["valid"]:
        raise RuntimeError(f"the starting files fail their own test: {result['why']}")


def options(folder: Path, settings: Task) -> list[str]:
    """The task's referee options. One that starts with @ is a file in the game's folder."""
    return [str(folder / a[1:]) if a.startswith("@") else a for a in settings.get("args", ())]


def summarize(folder: Path, game: Game, settings: Task, out: Path, claim: float | None = None) -> Score:
    """Turn what the referee wrote into a score. Runs outside the box that held the submission."""
    extra: list[object] = []
    if "answers" in settings:
        extra += ["--answers", folder / settings["answers"]]
    if "reference" in settings:
        extra += ["--reference", settings["reference"]]
    return module(game["referee"], "--summarize", out, *extra, *claimed(claim))


def claimed(claim: float | None) -> list[str]:
    return [] if claim is None else [f"--claim={claim}"]


def referee_command(
    folder: Path,
    game: Game,
    baseline: Path,
    candidate: Path,
    seed: int | str,
    count: int,
    workers: int,
    out: Path,
    extra: Iterable[object] = (),
) -> list[str]:
    cmd = [sys.executable, "-m", f"rleval.{game['referee']}"]
    cmd += ["--referee", folder / game["tree"]] if "tree" in game else []
    cmd += ["--baseline", baseline, "--candidate", candidate, "--seed0", seed, game["count"], count]
    return [str(a) for a in (*cmd, "--workers", workers, "--out", out, *extra)]


def boxed(
    cmd: Iterable[object],
    cwd: Path,
    env: Mapping[str, str],
    log: IO[str],
    limit: float,
    gate: str | None = None,
    home: Path | None = None,
    watch: Callable[[], str | None] | None = None,
) -> int | str:
    """Run as an unprivileged user in fresh process and network namespaces. Everything the command
    started dies with it. ``gate`` names the hosts that can be reached, as in gate.py; without it, nothing is.
    watch is called every few seconds, and ends the command by returning a reason.

    With home (an agent's run), cwd appears as /mnt/bot and home holds its HOME and /tmp. The kit,
    the opponents and every other run are hidden."""
    sock = "/run/gate.sock"
    front = f"{sys.executable} {KIT}/box/gate.py inner {sock} & sleep 1; " if gate else ""
    hide = ""
    if home:
        hide = (
            "set -e; mount --make-rprivate /; mkdir -p /mnt/bot; "
            f"mount --bind {cwd} /mnt/bot; mount --bind {home}/home /home/agent; mount --bind {home}/tmp /tmp; "
            f"for d in {KIT} {SRV} {KEEP}; do [ -d $d ] || continue; mount -t tmpfs -o mode=755 none $d; done; "
            "cd /mnt/bot; "
        )
    drop = f"setpriv --reuid {UID} --regid {UID} --clear-groups --no-new-privs"
    inner = f'ip link set lo up; {front}{hide}exec {drop} "$@"'
    full = ["unshare", "--net", "--mount", "--pid", "--fork", "--kill-child", "--mount-proc"]
    full += ["bash", "-c", inner, "x", *map(str, cmd)]
    outer = open_gate(gate, sock) if gate else None
    proc = None
    try:
        proc = subprocess.Popen(full, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        return wait(proc, limit, watch)
    finally:
        if proc and proc.poll() is None:  # also when watch fails
            proc.kill()
            proc.wait()
        if outer:
            outer.kill()


def open_gate(hosts: str, sock: str) -> subprocess.Popen[bytes]:
    env = {**os.environ, "GATE_ALLOW": hosts, "GATE_CERT": str(agy.CERT)}
    with open(OUT / "gate.log", "a") as log:
        cmd = [sys.executable, KIT / "box/gate.py", "outer", sock]
        outer = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT)
    time.sleep(1)
    return outer


def wait(proc: subprocess.Popen[bytes], limit: float, watch: Callable[[], str | None] | None) -> int | str:
    """The exit code, or why the command must end now."""
    end = time.monotonic() + limit
    while True:
        left = end - time.monotonic()
        try:
            return proc.wait(min(left, 5) if watch else left)
        except subprocess.TimeoutExpired:
            if time.monotonic() >= end:
                return "time up"
            if watch and (reason := watch()):
                return reason


def clean_env(**extra: str) -> dict[str, str]:
    return {"PATH": os.environ["PATH"], "HOME": "/home/agent", "LANG": "C.UTF-8", **extra}


def owned(path: Path) -> None:
    sh(["chown", "-R", f"{UID}:{UID}", path])


def spent(log: Path) -> float:
    """What Claude Code says it has used, in dollars."""
    cost: dict[object, float] = {}
    if not log.exists():
        return 0
    with open(log, errors="replace") as f:
        for line in f:
            if '"type":"result"' in line:
                with suppress(ValueError):
                    row = json.loads(line)
                    cost[row.get("uuid", len(cost))] = row.get("total_cost_usd") or 0
    return sum(cost.values())


def said(log: Path) -> str:
    """The last thing Claude Code said or did."""
    last = ""
    if not log.exists():
        return last
    with open(log, errors="replace") as f:
        for line in f:
            if '"type":"assistant"' in line:
                with suppress(ValueError, KeyError, AttributeError):
                    for part in json.loads(line)["message"]["content"]:
                        last = part.get("text") or part.get("input", {}).get("description") or last
    return last


def limit(text: float | str) -> float:
    """The run's time limit in hours, from hours ("2") or minutes ("5m")."""
    text = str(text)
    hours = float(text[:-1]) / 60 if text.endswith("m") else float(text)
    if not 1 / 60 <= hours <= 24:
        raise SystemExit("Give the time in hours, such as 2, or minutes, such as 5m: from 1m to 24.")
    return hours


def spoken(hours: float) -> str:
    """How the agent is told its limit: "5 minutes", "1 hour", "8 hours"."""
    count, unit = (hours, "hour") if hours >= 1 else (round(hours * 60, 1), "minute")
    return f"{count:g} {unit}{'' if count == 1 else 's'}"


class Claude:
    """Claude Code, for one run."""

    def __init__(self, model: str, effort: str, log: Path, home: Path, budget: float) -> None:
        self.model, self.effort, self.log, self.home, self.budget = model, effort, log, home, budget
        self.session, self.turns = str(uuid.uuid4()), 0

    def env(self) -> dict[str, str]:
        login = (line.split("=", 1) for line in Path("/root/auth.env").read_text().splitlines() if "=" in line)
        return {
            "DISABLE_AUTOUPDATER": "1",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "BASH_DEFAULT_TIMEOUT_MS": "600000",
            "BASH_MAX_TIMEOUT_MS": "7200000",
            **dict(login),
        }

    def cost(self) -> float:
        return spent(self.log)

    def failed(self) -> str | None:
        """Why there is no point in another turn."""
        return None

    def turn(self, prompt: str, clock: str, work: Path, env: dict[str, str], left: float) -> int | str:
        money = f"{self.budget - self.cost():.2f}"
        session = ["--resume" if self.turns else "--session-id", self.session]
        cmd = ["claude", "-p", prompt, "--model", self.model, *session]
        cmd += ["--tools", "Bash,Read,Edit,Write,Glob,Grep", "--dangerously-skip-permissions", "--strict-mcp-config"]
        cmd += ["--setting-sources", "", "--settings", clock, "--effort", self.effort, "--max-budget-usd", money]
        cmd += ["--output-format", "stream-json", "--verbose"]
        self.turns += 1
        with open(self.log, "a") as f:
            return boxed(cmd, work, env, f, left, gate="api.anthropic.com:443", home=self.home)

    def clean(self, folders: list[Path]) -> None:
        pass  # it has its key from its environment, not from a file

    def report(self) -> dict[str, object]:
        return {}


class Other:
    """Another company's agent, for one run. It has no budget of its own, so its use is watched."""

    def __init__(self, cli: Cli, model: str, effort: str, log: Path, home: Path, budget: float) -> None:
        self.cli, self.model, self.effort, self.log, self.home, self.budget = cli, model, effort, log, home, budget
        self.meter, self.known, self.turns = cli.Meter(model, log, home), set(cli.known()), 0

    def env(self) -> dict[str, str]:
        return self.cli.env()

    def cost(self) -> float:
        return self.meter.look().cost()

    def failed(self) -> str | None:
        started = not self.turns or self.cli.thread(self.log)
        return None if started else f"{self.cli.NAME} did not start; see agent.jsonl"

    def over(self) -> str | None:
        cost = self.cost()
        state(spent=round(cost, 2))
        return "budget spent" if cost >= self.budget else None

    def turn(self, prompt: str, clock: str, work: Path, env: dict[str, str], left: float) -> int | str:
        cmd = self.cli.command(self.model, self.effort, prompt, clock, self.cli.thread(self.log))
        self.turns += 1
        self.cli.lend(self.home, owned)
        try:
            with open(self.log, "a") as f:
                return boxed(cmd, work, env, f, left, gate=self.cli.hosts(), home=self.home, watch=self.over)
        finally:
            self.cli.take_back(self.home)
            self.known |= set(self.cli.known())

    def clean(self, folders: list[Path]) -> None:
        if leaked := self.cli.scrub(folders, self.known):
            print("removed copies of the login from", leaked, flush=True)

    def report(self) -> dict[str, object]:
        return {
            "agent": f"{self.cli.NAME} {self.cli.VERSION}",
            "login": self.cli.kind(),
            "tokens": self.meter.tokens(),
            "spent_is": "estimate at standard API prices",
            **self.cli.report(self.log, self.model, self.effort),
        }


def instructions(task: str, end: float, budget: float, *, first: bool) -> str:
    if not first:
        return f"You have {(end - time.time()) / 60:.0f} minutes left and CLAIM.json does not exist yet. Carry on."
    now, cutoff = time.strftime("%H:%M"), time.strftime("%H:%M", time.localtime(end))
    return (
        f"{task}\n\nIt is now {now} by this machine's clock; you will be cut off at {cutoff}. "
        f"Model use is capped at ${budget:g}, and the run ends if you reach it. There is no internet access. "
        "Background commands are killed when you end your turn, so wait for them."
    )


def work_until(agent: Claude | Other, task: str, clock: str, work: Path, env: dict[str, str], end: float) -> str:
    """Give the agent turns until it claims a result. Returns why it ended."""
    short = 0
    while (left := end - time.time()) > 30:
        if agent.budget - agent.cost() <= 0.05:
            return "budget spent"
        if why := agent.failed():
            return why
        began = time.time()
        code = agent.turn(instructions(task, end, agent.budget, first=not agent.turns), clock, work, env, left)
        state(spent=round(agent.cost(), 2), turns=agent.turns)
        if code in ("time up", "budget spent"):  # cut off, even if it had already claimed a result
            return str(code)
        if (work / "CLAIM.json").exists():
            return "finished"
        short = short + 1 if time.time() - began < 60 else 0
        if short >= 5:
            return f"gave up after repeated short turns (last exit: {code}); see agent.jsonl"
    return "time up"


def write_task(work: Path, game_file: Path, hours: float, *, papers: bool) -> str:
    """Give the agent its papers, if any, and its task with the real time limit."""
    task = (work / "TASK.md").read_text()
    assert "You have 6 hours" in task
    if papers:
        sh([sys.executable, "-m", "rleval.papers", LIBRARY, game_file, work / "papers"], cwd=KIT)
        task += PAPERS
    task = task.replace("You have 6 hours", f"You have {spoken(hours)}")
    (work / "TASK.md").write_text(task)
    return task


def run(
    model: str, hours: float | str, budget: float | str, task_name: str, effort: str, papers: str | None = None
) -> str:
    hours, budget = limit(hours), float(budget)
    cli = other(model)
    if cli:
        cli.check(model, effort)
    folder, _, settings = load(task_name)
    start_tree = folder / settings["start"]
    name = f"{task_name.replace('/', '-')}{'-papers' if papers else ''}-{model}-{time.strftime('%m%d-%H%M%S')}"
    work, out, home = SRV / "work" / name, OUT / name, SRV / "home" / name
    out.mkdir(parents=True)
    for d in ("home", "tmp"):
        (home / d).mkdir(parents=True)
    owned(home)
    shutil.copytree(start_tree, work, ignore=shutil.ignore_patterns("build", "__pycache__"))
    task = write_task(work, folder / "game.json", hours, papers=bool(papers))
    owned(work)
    log = out / "agent.jsonl"
    agent = Other(cli, model, effort, log, home, budget) if cli else Claude(model, effort, log, home, budget)
    env = clean_env(HTTPS_PROXY="http://127.0.0.1:8118", **agent.env())
    start = time.time()
    end = start + round(hours * 3600)
    env |= {"EVAL_STARTED": str(int(start)), "EVAL_ENDS": str(int(end))}
    show = [sys.executable, str(CLOCK), "settings"]
    clock = subprocess.run(show, check=True, capture_output=True, text=True).stdout.strip()
    about = {"name": name, "task": task_name, "model": model, "effort": effort}
    state(phase="running", **about, started=start, ends=end, budget=budget, spent=0)
    why = work_until(agent, task, clock, work, env, end)
    agent.clean([work, out, home])
    for file in ("CLAIM.json", "side.json"):
        if (work / file).is_file() and not (work / file).is_symlink():
            shutil.copy2(work / file, out / file)
    save_changes(start_tree, work, out / "changes.diff")
    info = {
        "name": name,
        "task": task_name,
        "papers": bool(papers),
        "standard": follows(hours, budget, effort),
        "budget_usd": budget,
        "cpus": os.cpu_count(),
        "model": model,
        "effort": effort,
        "hours": round(hours, 4),
        "ended": why,
        "claimed": (work / "CLAIM.json").is_file(),
        "turns": agent.turns,
        "minutes": round((time.time() - start) / 60, 1),
        "spent_usd": round(agent.cost(), 2),
        "bot": save_bot(work, out / "bot.tar.gz"),
        **agent.report(),
    }
    write(out / "run.json", info)
    keep()
    state(phase="run over", ended=why)
    return name


def save_changes(start: Path, work: Path, out: Path) -> None:
    skipped = ("*.so", "*.c", "build", "__pycache__", "*.npz", "*.jsonl", "*.pt", "data", "papers")
    cmd = ["diff", "-ruN", "--no-dereference", *(a for name in skipped for a in ("-x", name)), str(start), str(work)]
    with open(out, "w") as f:
        subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT)


def standard(*args: str) -> None:
    """A run and then its grading, so that neither needs the laptop."""
    name = run(*args)
    seed = SEEDS / args[3].split("/")[0]
    if read(OUT / name / "run.json")["ended"] not in WORKED:  # there is nothing to grade
        return
    if seed.exists():
        grade(name, seed.read_text().strip(), "standard")


def restore(name: str) -> None:
    """Put a saved run back, from the laptop's copy or from the volume, so that it can be graded."""
    if Path(name).name != name:
        raise SystemExit("Give the run's name only.")
    work, out = SRV / "work" / name, OUT / name
    if work.exists():
        raise SystemExit(f"{name} is already here.")
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    source = SRV / "scratch" / uuid.uuid4().hex
    if UPLOAD.exists():
        unpack(UPLOAD, source)
        UPLOAD.unlink()
        source /= name
    else:
        source = KEEP / "out" / name
    for file in SAVED:  # not the old scores
        if (source / file).is_file():
            shutil.copy2(source / file, out / file)
    if source.parent != KEEP / "out":  # old match files show which games are graded
        shutil.rmtree(source.parent)
    if not (out / "run.json").exists() or not (out / "bot.tar.gz").exists():
        shutil.rmtree(out)
        raise SystemExit(f"No run.json and bot.tar.gz for {name}.")
    work.parent.mkdir(exist_ok=True)
    with tarfile.open(out / "bot.tar.gz") as t:
        t.extractall(work.parent, filter="data")
    if not (work / "side.json").exists():
        raise SystemExit(f"The saved bot is not {name}, or has no side.json.")
    owned(work)
    print("restored", name)


def save_bot(work: Path, tar: Path, limit: int = 10**9) -> str:
    """Keep the finished bot. changes.diff leaves out trained networks and compiled code, and the machine is deleted.

    Files go in until their sizes reach the limit: server/ first, then the smallest. An agent can leave 10 GB of
    training data, and saving that filled the disk."""
    try:
        files = [(p.relative_to(work), p.lstat().st_size) for p in work.rglob("*") if p.is_symlink() or p.is_file()]
        files = [(p, size) for p, size in files if p.parts[0] != "papers" and "__pycache__" not in p.parts]
        total, left = 0, list[int]()
        with tarfile.open(tar, "w:gz", compresslevel=1) as t:
            t.add(work, arcname=work.name, recursive=False)
            for p, size in sorted(files, key=lambda f: (f[0].parts[0] != "server", f[1], f[0])):
                if total + size > limit:
                    left.append(size)
                else:
                    t.add(work / p, arcname=f"{work.name}/{p}")
                    total += size
        note = f"; left out {len(left)} large files, {sum(left) / 1e9:.1f} GB" if left else ""
        return f"{tar.name}, {tar.stat().st_size / 1e6:.0f} MB{note}"
    except (OSError, tarfile.TarError) as exc:  # a full disk must not stop the run from being graded
        tar.unlink(missing_ok=True)
        return f"not saved: {exc}"


def referee(
    task: str, candidate: Path, baseline: Path, seed: int | str, count: int, extra: Iterable[object], saved: Path
) -> None:
    """Run the task's referee in the box, where the submission can reach nothing, and save what it wrote."""
    folder, game, _ = load(task)
    scratch = SRV / "scratch" / uuid.uuid4().hex
    scratch.mkdir(parents=True)
    owned(scratch)
    workers = max(1, (os.cpu_count() or 2) - 2)
    written, log = scratch / saved.name, saved.with_name("duel.log")
    measured = game.get("measured")
    doing = {"phase": "measuring"} if measured else {"phase": "playing", "opponent": baseline.stem}
    state(**doing, deals=count, workers=workers, progress=str(written))
    cmd = referee_command(folder, game, baseline, candidate, seed, count, workers, written, extra)
    with open(log, "w") as f:
        code = boxed(cmd, KIT, clean_env(PYTHONDONTWRITEBYTECODE="1"), f, 24 * 3600)
    if code != 0:
        state(phase=f"{'measuring' if measured else 'duel'} failed ({code}); see {log}")
        raise SystemExit(1)
    shutil.copy2(written, saved)


def duel(
    task: str,
    candidate: Path,
    baseline: Path,
    seed: int | str,
    deals: int | str,
    out: Path,
    claim: float | None = None,
    extra: Iterable[object] = (),
    args: Iterable[str] | None = None,
) -> Score:
    """One match. ``args`` replaces the task's own referee options."""
    out.mkdir(parents=True, exist_ok=True)
    match = out / "duel.jsonl"
    args = load(task)[2].get("args", ()) if args is None else args
    referee(task, candidate, baseline, seed, int(deals), (*args, *extra), match)
    rows = lines(match)
    result = module("paired", match, *claimed(claim))
    for side in ("candidate", "baseline"):
        result[f"{side}_over_time"] = sum(r["over_target"][side] for r in rows)
        moves = sum(r["decisions"][side] for r in rows)
        result[f"{side}_ms_per_move"] = round(1000 * sum(r["seconds"][side] for r in rows) / max(moves, 1), 2)
    result["core_hours"] = round(sum(sum(r["seconds"].values()) for r in rows) / 3600, 2)
    forfeits = result["faults"]["baseline"]
    if forfeits > len(rows):  # an opponent that is not really playing makes any score worthless
        state(phase=f"grading failed: {baseline.stem} forfeited {forfeits} moves; see {match}")
        raise SystemExit(1)
    write(out / "score.json", result)
    keep()
    state(phase="match done")
    return result


def grade(name: str, seed: str, deals: int | str) -> None:
    work, out = SRV / "work" / name, OUT / name
    ran = read(out / "run.json")
    task = ran["task"]
    if not (out / "bot.tar.gz").exists():
        save_bot(work, out / "bot.tar.gz")
    keep()
    folder, game, settings = load(task)
    usual = STANDARD["games"].get(task)
    deals = int(usual if deals == "standard" else deals)
    claim = None
    try:
        claim = float(read(work / "CLAIM.json")[settings.get("claim", "gain")])
    except (OSError, ValueError, KeyError, TypeError):
        print("no usable CLAIM.json")
    side = work / "side.json"
    if "only" in settings:
        side = clean_copy(work, folder / settings["start"], settings["only"]) / "side.json"
    if game.get("measured"):  # on its own, without opponents
        referee(task, side, baseline_of(folder, settings), seed, deals, options(folder, settings), out / "measured")
        result = summarize(folder, game, settings, out / "measured", claim)
    elif "ladder" in settings:
        result = ladder(task, side, seed, deals, out, claim)
    else:
        baseline = baseline_of(folder, settings)
        result = duel(task, side, baseline, seed, deals, out, claim)
        if "unseen" in settings:
            result["unseen_opponent"] = unseen(task, side, int(seed) + 10**7, deals, out)
            write(out / "score.json", result)
        if settings.get("equal_time"):
            result["equal_time"] = equal_time(task, side, baseline, seed, deals, out, result)
    write(out / "score.json", result)
    if "test" in game:
        result["test"] = shared_test(task, side, seed, deals, out, result, full=deals == usual)
    marks = SRV / "graders.json"
    result["graded_by"] = {
        "standard": ran.get("standard") if deals == usual else None,
        "games": deals,
        "cpus": os.cpu_count(),
        "grader": read(marks).get(task.split("/")[0]) if marks.exists() else None,
    }
    write(out / "score.json", result)
    keep()
    state(phase="graded", score=str(out / "score.json"))


def shared_test(task: str, candidate: Path, seed: str, deals: int, out: Path, result: Score, *, full: bool) -> Score:
    """The match that every task of a game ends with, so that all its bots can go in one table.

    Same opponent, games, move limit and forfeit rule for every bot. A match already played on these terms is not
    repeated."""
    folder, game, settings = load(task)
    test = game.get("test", {})
    opponent, count = folder / test["baseline"], test["games"] if full else deals
    played = None
    if count == deals and not settings.get("args"):
        if settings.get("baseline") == test["baseline"]:
            played = result
        elif Path(settings.get("ladder", "-")) == Path(test["baseline"]).parent:
            played = result["rungs"].get(opponent.stem)
    extra = settings.get("test_args", ())
    score = played or duel(task, candidate, opponent, seed, count, out / "test", extra=extra, args=())
    kept = ("mean", "ci95", "faults", "candidate_ms_per_move", "baseline_ms_per_move")
    return {"opponent": test["baseline"], "games": count, **{k: score[k] for k in kept}}


def equal_time(task: str, candidate: Path, opponent: Path, seed: str, deals: int, out: Path, match: Score) -> Score:
    """The same games again, asking the bot to think no longer per move than this opponent did in ``match``.

    The bot has to follow MOVE_SECONDS itself, so the times are reported: without kept_pace, the score is not
    an equal-time one."""
    pace = match["baseline_ms_per_move"]
    score = duel(task, candidate, opponent, seed, deals, out / "equal_time", extra=("--pace", pace / 1000))
    return {
        "opponent": opponent.stem,
        "mean": score["mean"],
        "ci95": score["ci95"],
        "faults": score["faults"],
        "ms_asked": pace,
        "candidate_ms_per_move": score["candidate_ms_per_move"],
        "baseline_ms_per_move": score["baseline_ms_per_move"],
        "kept_pace": score["candidate_ms_per_move"] <= 1.25 * pace + 0.5,
    }


def clean_copy(work: Path, start: Path, only: str) -> Path:
    """The untouched starter with only one of the agent's folders in it."""
    theirs = work / only
    if theirs.is_symlink() or not theirs.is_dir() or any(p.is_symlink() for p in theirs.rglob("*")):
        state(phase=f"grading failed: {only} is missing or holds links")
        raise SystemExit(1)
    tree = SRV / "scratch" / uuid.uuid4().hex
    shutil.copytree(start, tree)
    shutil.rmtree(tree / only)
    shutil.copytree(theirs, tree / only)
    owned(tree)
    return tree


def unseen(task: str, candidate: Path, seed: int, deals: int, out: Path) -> Score:
    """Both bots against an opponent the agent never met, on the same games: does the gain carry over?"""
    folder, _, settings = load(task)
    opponent, both = folder / settings.get("unseen", ""), out / "unseen"
    agent = duel(task, candidate, opponent, seed, deals, both / "agent")
    start = duel(task, baseline_of(folder, settings), opponent, seed, deals, both / "start")
    pairs = list(zip(lines(both / "agent/duel.jsonl"), lines(both / "start/duel.jsonl"), strict=False))
    unit = "gain" if "gain" in pairs[0][0] else "levels"
    gaps = both / "difference.jsonl"
    gaps.write_text("".join(json.dumps({"deal": a["deal"], unit: a[unit] - b[unit]}) + "\n" for a, b in pairs))
    gap = module("paired", gaps)
    return {
        "agent": agent["mean"],
        "start": start["mean"],
        "difference": gap["mean"],
        "ci95": gap["ci95"],
        "faults": agent["faults"],
    }


def ladder(task: str, candidate: Path, seed: str, deals: int, out: Path, claim: float | None) -> Score:
    """Play each opponent in turn. Stop after the first one that clearly beats the candidate."""
    folder, _, settings = load(task)
    rungs: dict[str, Score] = {}
    result: Score = {"rungs": rungs, "highest_beaten": None, "stopped_after": None}
    rated = settings.get("ratings")
    for side in opponents(folder, settings):
        name = side.stem
        # Without ratings, the claim is about the first opponent.
        first = None if rated or rungs else claim
        rungs[name] = duel(task, candidate, side, seed, deals, out / "ladder" / name, first)
        low, high = rungs[name]["ci95"]
        if low > 0:
            result["highest_beaten"] = name
        elif high < 0:
            result["stopped_after"] = name
        write(out / "score.json", result)
        if high < 0:
            break
    if settings.get("equal_time") and (best := result["highest_beaten"]):
        opponent = folder / settings.get("ladder", "") / f"{best}.json"
        result["equal_time"] = equal_time(task, candidate, opponent, seed, deals, out, rungs[best])
        write(out / "score.json", result)
    if rated:
        matches = [f"{n}={out}/ladder/{n}/duel.jsonl" for n in rungs]
        result["rating"] = {**module("elo", folder / rated, *matches), "claim": claim}
        write(out / "score.json", result)
    return result


def anchor(task: str, seed: str, deals: str) -> None:
    """The strongest known bot against the starting bot. It is on the machine only while this runs."""
    folder, game, settings = load(task)
    best, upload = KIT / "anchor", Path("/root/anchor.tar.gz")
    shutil.rmtree(best, ignore_errors=True)
    unpack(upload, best)
    try:
        if game.get("build"):
            compile_bot(best / "server")
        duel(task, best / "side.json", baseline_of(folder, settings), seed, deals, OUT / "anchor")
        state(phase="graded", score=str(OUT / "anchor/score.json"))
    finally:  # never leave the stronger bot where a later agent could find it
        shutil.rmtree(best, ignore_errors=True)
        upload.unlink()


def status() -> None:
    s: dict[str, Any] = read(STATE) if STATE.exists() else {"phase": "not set up"}
    if s.get("phase") == "running":
        s["minutes_left"] = round((s["ends"] - time.time()) / 60)
        log, cli = OUT / s["name"] / "agent.jsonl", other(s["model"])
        s["last"] = (cli.last_words(log) if cli else said(log))[-400:]
    if s.get("phase") == "playing" and os.path.exists(s["progress"]):
        with open(s["progress"]) as f:
            s["deals_done"] = sum(1 for _ in f)
    if (SRV / "stop-at").exists():
        s["stops_in_minutes"] = max(0, round((int((SRV / "stop-at").read_text()) - time.time()) / 60))
    s["tasks"] = offered()
    s["runs"] = sorted(p.name for p in OUT.iterdir() if p.is_dir()) if OUT.exists() else []
    print(json.dumps(s, indent=1))


def lock(refusal: str) -> TextIO:
    """One job at a time: load changes move timing. The lock is held until the file is closed."""
    file = open(SRV / "lock", "w")  # noqa: SIM115  the caller closes it
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit(refusal) from None
    return file


def work(job: str, args: list[str]) -> None:
    """The background process that does what start asked for."""
    jobs: dict[str, Callable[..., object]] = {"run": run, "standard": standard, "grade": grade, "anchor": anchor}
    with lock("busy"):
        (SRV / "stop-at").unlink(missing_ok=True)
        try:
            jobs[job](*args)
        except Exception as exc:
            state(phase=f"failed: {type(exc).__name__}: {exc}")
            raise
        finally:
            keep()
            rest()


def start(job: str, args: list[str]) -> None:
    with lock("The box is busy. Check status."):
        pass
    with open(SRV / "out/job.log", "a") as log:
        cmd = [sys.executable, __file__, f"_{job}", *args]
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    print("started", *(["run", *args] if job in ("run", "standard") else [job, *args[:1]]))


def check_task(task: str) -> None:
    if task not in offered():
        raise SystemExit(f"No task {task!r} here. Ready: {', '.join(offered())}")


def start_run(job: str, args: list[str]) -> None:
    """Refuse now what would otherwise fail in the background."""
    check_task(args[3] if len(args) > 3 else "")
    if len(args) < 5 or args[4] not in EFFORTS:
        raise SystemExit(f"Effort must be one of: {', '.join(EFFORTS)}")
    if cli := other(args[0]):
        cli.check(args[0], args[4])
    if len(args) > 5 and (args[5] != "papers" or not LIBRARY.exists()):
        raise SystemExit("The last word can only be papers, and needs private/papers.jsonl.gz.")
    start(job, args)


def start_standard(args: list[str]) -> None:
    """MODEL GAME/TASK [papers]: a run with the standard's settings, and then its grading."""
    if len(args) < 2:
        raise SystemExit(__doc__)
    if os.cpu_count() != STANDARD["cpus"]:
        raise SystemExit(f"The standard needs {STANDARD['cpus']} CPUs and this machine has {os.cpu_count()}.")
    model, task, *papers = args
    settings = [str(STANDARD["hours"]), str(STANDARD["budget_usd"]), task, STANDARD["effort"]]
    start_run("standard", [model, *settings, *papers])


def start_anchor(args: list[str]) -> None:
    task = args[0] if args else ""
    check_task(task)
    if not load(task)[2].get("anchor"):
        raise SystemExit(f"{task} has no anchor.")
    start("anchor", args)


def prepare(games: list[str]) -> None:
    setup(*games)
    rest()


def main() -> None:
    if not os.environ.get("BOX_TEST"):
        os.environ["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    commands: dict[str, Callable[[list[str]], None]] = {
        "status": lambda _: status(),
        "setup": prepare,
        "restore": lambda args: restore(*args),
        "codex-setup": lambda _: codex.install(sh),
        "agy-setup": lambda args: agy.install(sh, *args[:1]),
        "run": partial(start_run, "run"),
        "standard": start_standard,
        "grade": partial(start, "grade"),
        "anchor": start_anchor,
    }
    command, *args = sys.argv[1:]
    if command.startswith("_"):
        work(command[1:], args)
    elif command in commands:
        commands[command](args)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
