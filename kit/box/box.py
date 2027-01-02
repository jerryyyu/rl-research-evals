"""Runs on the Fly machine. The laptop script calls it; you should not need to.

setup | standard MODEL GAME/TASK [papers] | run MODEL HOURS BUDGET GAME/TASK EFFORT [papers] [team=N] [target] | grade NAME SEED DEALS|standard | anchor GAME/TASK SEED DEALS | restore NAME | status
"""
import fcntl, hashlib, json, os, secrets, shutil, signal, subprocess, sys, tarfile, threading, time, uuid
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agy_agent as agy  # noqa: E402
import codex_agent as codex  # noqa: E402
import crew  # noqa: E402

KIT, SRV = Path("/opt/kit"), Path("/srv")
GAMES, OUT, STATE = KIT / "games", SRV / "out", SRV / "state.json"
REFEREE = ("__init__", "duel", "paired")  # what every game needs; game.json names the rest
KEEP = Path("/keep")  # a volume: it survives the machine stopping, which wipes everything else
SEEDS, UPLOAD = Path("/root/seeds"), Path("/root/restore.tar.gz")
IDLE = 3600  # seconds the machine stays on after its last job
CLOCK = Path("/opt/rl-clock/clock.py")  # outside the kit, which the agent cannot see
LIBRARY = KIT / "private/papers.jsonl.gz"
TARGETS = KIT / "targets"  # targets.json, and opponents that only a target uses
STATE_LOCK = threading.Lock()  # a team's agents all report here
PAPERS = """
## Research papers

`papers/` holds reinforcement-learning and game-playing research papers as plain text, for you to use as you
see fit. `papers/index.tsv` lists each one's file, year and title, and `papers/abstracts.txt` holds the
abstracts. There are too many to read: search them. Papers about this game were taken out.
"""
FINISH = """
## When to finish

Deliver the strongest bot you can, and use all of your time to get there. A small gain, or beating the opponents you have here, is not a
reason to stop. When an idea stops paying off, try a different one. Writing CLAIM.json and ending your turn ends the run, so do that only
in the last {minutes} minutes. Keep a working bot in place before that, in case you are cut off.
"""
PEOPLE = """
## The bot has to play with people

It will partner people and other bots, not only copies of itself, so it may not pass its partner secret messages:

- No private codes. Don't give a meaning to anything the rules ignore, such as the order in which the cards of one play are listed, or how
  long a move takes. Don't read such things in what others play either.
- Don't choose cards by a scheme that only a partner running the same code would understand. Learning from which cards someone
  played is fine, as long as it holds up when that player is a person or another bot.

Check that your bot still plays well when its partner is a different bot. A gain that needs a copy of itself as partner does not count. Say in
CLAIM.json how you checked.
"""
CLAUDE_VERSION = "2.1.358"
UID = 1500
STANDARD = json.loads((Path(__file__).resolve().parent / "standard.json").read_text())  # the rules every compared run follows
EFFORTS = ("low", "medium", "high", "xhigh", "max")


def other(model):
    """What runs this model, if it isn't Claude Code."""
    return next((cli for cli in (codex, agy) if cli.mine(model)), None)


def load(task):
    """The game's folder, its settings and the task's settings, for a name like go/scratch."""
    name, _, kind = task.partition("/")
    folder = GAMES / name
    game = json.loads((folder / "game.json").read_text())
    return folder, game, game["tasks"][kind]


def offered():
    """Every task whose files are here."""
    names = [f"{p.parent.name}/{t}" for p in sorted(GAMES.glob("*/game.json")) for t in json.loads(p.read_text())["tasks"]]
    return [n for n in names if (load(n)[0] / load(n)[2]["start"] / "TASK.md").exists()]


def sh(cmd, **kw):
    print("+", cmd if isinstance(cmd, str) else " ".join(map(str, cmd)), flush=True)
    subprocess.run(cmd, shell=isinstance(cmd, str), check=True, **kw)


def state(**kw):
    with STATE_LOCK:
        old = json.loads(STATE.read_text()) if STATE.exists() else {}
        old.update(kw)
        new = STATE.with_suffix(".new")
        new.write_text(json.dumps(old, indent=1))
        new.replace(STATE)  # so status never reads half a file


def check_volume():
    if not os.path.ismount(KEEP):
        raise SystemExit("No volume at /keep, so results would be lost when the machine stops. Make the machine with up.")
    KEEP.chmod(0o700)  # finished runs are not for agents or bots to read


def keep():
    """Copy every run's results to the volume. A failure is reported, not raised: the run itself is still good."""
    if not KEEP.is_dir():
        return

    def copy(source, target):
        a, b = os.stat(source), os.stat(target) if os.path.exists(target) else None
        if not b or (a.st_size, int(a.st_mtime)) != (b.st_size, int(b.st_mtime)):
            shutil.copy2(source, target)
    try:
        shutil.copytree(OUT, KEEP / "out", copy_function=copy, dirs_exist_ok=True)
        state(kept=time.strftime("%FT%TZ", time.gmtime()), keep_error=None)
    except (OSError, shutil.Error) as exc:
        print("could not copy to /keep:", exc, flush=True)
        state(keep_error=str(exc)[:300])


def rest():
    """Let keeper.sh stop the machine once it has been idle for a while."""
    (SRV / "stop-at").write_text(str(int(time.time()) + IDLE))


def compile_bot(server):
    sh([sys.executable, "setup.py", "-q", "build_ext", "--inplace"], cwd=server)


def unpack(tar, dest):
    dest.mkdir(parents=True)
    with tarfile.open(tar) as t:
        t.extractall(dest, filter="data")


def setup(*only):
    """Prepare the machine, for the named games or for all of them."""
    if not os.environ.get("BOX_TEST"):
        check_volume()
        sh("apt-get update -qq && apt-get install -y -qq iproute2 procps nodejs npm ripgrep >/dev/null")
        sh([sys.executable, "-m", "pip", "install", "-q", "numpy", "cython", "setuptools"])
        sh([sys.executable, "-m", "pip", "install", "-q", "torch", "--index-url", "https://download.pytorch.org/whl/cpu"])
        sh(["npm", "install", "-g", "--silent", f"@anthropic-ai/claude-code@{CLAUDE_VERSION}"])
        sh(["useradd", "-m", "-u", str(UID), "agent"])
    OUT.mkdir(parents=True, exist_ok=True)
    CLOCK.parent.mkdir(exist_ok=True)
    shutil.copy2(KIT / "rleval/clock.py", CLOCK)
    CLOCK.chmod(0o644)
    shutil.copy2(Path(__file__).resolve().parent / "agy_hook.py", CLOCK.parent)
    if (KIT / "private/games").exists():  # starters and opponents that are not in the public repository
        (KIT / "private").chmod(0o700)  # it stays here, and a bot being graded can read the kit's other folders
        shutil.copytree(KIT / "private/games", GAMES, dirs_exist_ok=True)
        for tar in GAMES.glob("*/trees.tar.gz"):
            with tarfile.open(tar) as t:
                t.extractall(tar.parent, filter="data")  # may hold hidden answers, which setup_game locks before any bot runs
            tar.unlink()
    games = {n.split("/")[0] for n in offered()}
    if missing := set(only) - games:
        raise SystemExit(f"No such game here: {', '.join(sorted(missing))}. There are {', '.join(sorted(games))}.")
    for name in sorted(games):
        if only and name not in only:
            continue
        try:
            mark(name)
            setup_game(name)
        except (subprocess.CalledProcessError, RuntimeError) as exc:
            print(f"{name.upper()} IS OFF, other games still work: {exc}", flush=True)
            shutil.rmtree(GAMES / name)
    for name in sorted(games):
        if only and name not in only:
            shutil.rmtree(GAMES / name, ignore_errors=True)
    if not offered():
        raise SystemExit("No task is ready.")
    if (KIT / "private/targets").exists():
        setup_targets()
    sh(["claude", "--version"])
    sh([sys.executable, "-c", "import torch; print('torch', torch.__version__, 'cpus', torch.get_num_threads())"],
       cwd=KIT)
    state(phase="ready")


def mark(name):
    """Fingerprint a game's referee, starters and opponents, before setup builds anything. Scores with the same one are comparable."""
    path = SRV / "graders.json"
    marks = json.loads(path.read_text()) if path.exists() else {}
    if name in marks:  # setup was run again: the folder now holds built files
        return
    folder = GAMES / name
    files = {f"rleval/{f}.py": KIT / f"rleval/{f}.py" for f in (*REFEREE, *json.loads((folder / "game.json").read_text())["files"])}
    files |= {str(p.relative_to(folder)): p for p in folder.rglob("*")
              if p.is_file() and "__pycache__" not in p.parts}
    total = hashlib.sha256()
    for rel, p in sorted(files.items()):
        total.update(f"{rel} {hashlib.sha256(p.read_bytes()).hexdigest()}\n".encode())
    path.write_text(json.dumps({**marks, name: total.hexdigest()[:12]}, indent=1))


def target_for(task):
    """What a run of this task must reach before the kit lets it stop, or None."""
    path = TARGETS / "targets.json"
    return json.loads(path.read_text()).get(task) if path.exists() else None


def rival(task, match):
    """A target's opponent: a side file in the game's folder, or in the targets folder if the name starts with @."""
    name = match["opponent"]
    return TARGETS / name[1:] if name.startswith("@") else load(task)[0] / name


def setup_targets():
    """Copy the targets in, and make sure each opponent plays on this machine."""
    shutil.copytree(KIT / "private/targets", TARGETS, dirs_exist_ok=True)
    ready = {}
    for task, target in json.loads((TARGETS / "targets.json").read_text()).items():
        if task not in offered():
            continue
        folder, game, settings = load(task)
        try:
            for match in target["matches"]:
                side, out = rival(task, match), Path(f"/tmp/check-{uuid.uuid4().hex}.jsonl")
                sh(referee_command(folder, game, side, side, 1, 1, 1, out, match.get("args", options(folder, settings))), cwd=KIT)
                if any(n > 5 for n in json.loads(out.read_text())["faults"].values()):
                    raise RuntimeError(f"{match['opponent']} does not play properly here")
            ready[task] = target
        except (subprocess.CalledProcessError, RuntimeError, OSError) as exc:
            print(f"THE TARGET OF {task} IS OFF, the task still works: {exc}", flush=True)
    (TARGETS / "targets.json").write_text(json.dumps(ready, indent=1))


def finish_note(seconds):
    """Tells the agent to use its whole run: the last 20 minutes are for finishing, or a tenth of a short run."""
    return FINISH.format(minutes=max(1, round(min(crew.LAST, seconds / 10) / 60)))


def people_note(game):
    """Sheng Ji bots play beside people on a real site. A speed task has to keep the original's cards, so it has its own referee and no such rule."""
    return PEOPLE if game["referee"] in ("duel", "duel_clock") else ""


def follows(hours, budget, effort):
    """The name of the standard these run settings follow, or None."""
    same = (float(hours), float(budget), effort, os.cpu_count()) == tuple(STANDARD[k] for k in ("hours", "budget_usd", "effort", "cpus"))
    return STANDARD["name"] if same else None


def setup_game(name):
    folder = GAMES / name
    game = json.loads((folder / "game.json").read_text())
    for source, target in game.get("copy", {}).items():
        shutil.copy2(KIT / source, folder / target)
    for task in game["tasks"].values():  # agents get the same referee that grades them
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
        for task in game["tasks"].values():
            check_measured(folder, game, task)
        return
    # Every opponent must start and play on this machine.
    rivals = {side for t in game["tasks"].values() for side in
              (sorted((folder / t["ladder"]).glob("*.json")) if "ladder" in t else [folder / t["baseline"]])}
    checks = []
    for side in sorted(rivals):
        out = Path(f"/tmp/check-{uuid.uuid4().hex}.jsonl")
        checks.append((side, out, subprocess.Popen(referee_command(folder, game, side, side, 1, 1, 1, out), cwd=KIT)))
    for side, out, proc in checks:
        proc.wait()
        if proc.returncode or json.loads(out.read_text())["faults"]["baseline"] > 5:
            raise RuntimeError(f"{side.stem} does not play properly here")


def check_measured(folder, game, settings):
    """The starting files must pass their own test here. Hidden answers become readable by root alone."""
    if "answers" in settings:
        (folder / settings["answers"]).chmod(0o600)
    out = Path(f"/tmp/check-{uuid.uuid4().hex}")
    sh(referee_command(folder, game, folder / settings["baseline"], folder / settings["start"] / "side.json", 1, game.get("check", 1), 1, out, options(folder, settings)), cwd=KIT)
    result = summarize(folder, game, settings, out)
    if not result["valid"]:
        raise RuntimeError(f"the starting files fail their own test: {result['why']}")


def options(folder, settings):
    """The task's referee options. One that starts with @ is a file in the game's folder."""
    return [str(folder / a[1:]) if a.startswith("@") else a for a in settings.get("args", ())]


def summarize(folder, game, settings, out, claim=None):
    """Turn what the referee wrote into a score. Runs outside the box that held the submission."""
    cmd = [sys.executable, "-m", f"rleval.{game['referee']}", "--summarize", out]
    if "answers" in settings:
        cmd += ["--answers", folder / settings["answers"]]
    if "reference" in settings:
        cmd += ["--reference", settings["reference"]]
    if claim is not None:
        cmd += [f"--claim={claim}"]
    return json.loads(subprocess.run(list(map(str, cmd)), cwd=KIT, check=True, capture_output=True, text=True).stdout)


def referee_command(folder, game, baseline, candidate, seed, count, workers, out, extra=()):
    tree = ["--referee", folder / game["tree"]] if "tree" in game else []
    return list(map(str, [sys.executable, "-m", f"rleval.{game['referee']}", *tree, "--baseline", baseline, "--candidate", candidate,
                          "--seed0", seed, game["count"], count, "--workers", workers, "--out", out, *extra]))


def boxed(cmd, cwd, env, log, limit, gate=False, home=None, watch=None, team=None, apart=False, procs=None):
    """Run as an unprivileged user in fresh process and network namespaces. Everything the command
    started dies with it. With gate, the model API is reachable; without it, nothing is. A gate given as text names
    the hosts to allow, as in gate.py. watch is called every few seconds, and ends the command by returning a reason.

    With home (an agent's run), cwd appears as /mnt/bot and home holds its HOME and /tmp. The kit,
    the opponents and every other run are hidden. team is a folder to show as /mnt/team.

    With apart, for a bot that plays while its run is still going, there is nowhere to leave a message for the agent:
    the run's folders are hidden, and /tmp and /dev/shm are its own. procs is a list that gets the process."""
    sock = f"/run/gate-{uuid.uuid4().hex[:12]}.sock"  # one each, because a team's agents run at the same time
    front = f"{sys.executable} {KIT}/box/gate.py inner {sock} & sleep 1; " if gate else ""
    hide = ("set -e; mount --make-rprivate /; mkdir -p /mnt/bot; "
            f"mount --bind {cwd} /mnt/bot; mount --bind {home}/home /home/agent; mount --bind {home}/tmp /tmp; "
            f"{f'mkdir -p /mnt/team; mount --bind {team} /mnt/team; ' if team else ''}"
            f"for d in {KIT} {SRV} {KEEP}; do [ -d $d ] || continue; mount -t tmpfs -o mode=755 none $d; done; cd /mnt/bot; ") if home else ""
    if apart:
        hide = ("set -e; mount --make-rprivate /; for d in /tmp /var/tmp /dev/shm; do mount -t tmpfs -o mode=1777 none $d; done; "
                f"for d in {SRV}/work {SRV}/home {SRV}/team /home/agent; do [ -d $d ] || continue; mount -t tmpfs -o mode=755 none $d; done; ")
    inner = f'ip link set lo up; {front}{hide}exec setpriv --reuid {UID} --regid {UID} --clear-groups --no-new-privs "$@"'
    full = ["unshare", "--net", "--mount", "--pid", "--fork", "--kill-child", "--mount-proc",
            "bash", "-c", inner, "x", *map(str, cmd)]
    outer = proc = None
    try:
        if gate:
            outer = subprocess.Popen([sys.executable, KIT / "box/gate.py", "outer", sock],
                                     env={**os.environ, "GATE_ALLOW": gate, "GATE_CERT": str(agy.CERT)} if isinstance(gate, str) else None,
                                     stdout=open(OUT / "gate.log", "a"), stderr=subprocess.STDOUT)
            time.sleep(1)
        proc = subprocess.Popen(full, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT)
        if procs is not None:
            procs.append(proc)
        end = time.monotonic() + limit
        while True:
            left = end - time.monotonic()
            try:
                return proc.wait(min(left, 5) if watch else left)
            except subprocess.TimeoutExpired:
                reason = "time up" if time.monotonic() >= end else watch() if watch else None
                if reason:
                    return reason
    finally:
        if proc and proc.poll() is None:  # also when watch fails
            for pid in crew.family(proc.pid):  # --kill-child stops working once setpriv has changed the user
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            proc.wait()
        if outer:
            outer.kill()
            Path(sock).unlink(missing_ok=True)


def clean_env(**extra):
    return {"PATH": os.environ["PATH"], "HOME": "/home/agent", "LANG": "C.UTF-8", **extra}


def owned(path):
    sh(["chown", "-R", f"{UID}:{UID}", path])


def spent(log):
    cost = {}
    for line in open(log, errors="replace"):
        if '"type":"result"' in line:
            try:
                row = json.loads(line)
                cost[row.get("uuid", len(cost))] = row.get("total_cost_usd") or 0
            except ValueError:
                pass
    return sum(cost.values())


def limit(text):
    """The run's time limit in hours, from hours ("2") or minutes ("5m")."""
    text = str(text)
    hours = float(text[:-1]) / 60 if text.endswith("m") else float(text)
    if not 1 / 60 <= hours <= 24:
        raise SystemExit("Give the time in hours, such as 2, or minutes, such as 5m: from 1m to 24.")
    return hours


def spoken(hours):
    """How the agent is told its limit: "5 minutes", "1 hour", "8 hours"."""
    count, unit = (hours, "hour") if hours >= 1 else (round(hours * 60, 1), "minute")
    return f"{count:g} {unit}{'' if count == 1 else 's'}"


def extras(words):
    """papers, the team's size and whether there is a target, from the words after the effort."""
    papers, size, target = False, 1, False
    for word in words:
        if word == "papers":
            papers = True
        elif word == "target":
            target = True
        elif word.startswith("team=") and word[5:].isdigit() and 1 <= int(word[5:]) <= crew.MAX:
            size = int(word[5:])
        else:
            raise SystemExit(f"Unknown word {word!r}. After the effort you can add papers, team=2 to team={crew.MAX}, and target.")
    return papers, size, target


def run(model, hours, budget, task_name, effort, *words):
    papers, size, target = extras(words)
    hours = limit(hours)
    cli = other(model)
    if cli:
        cli.check(model, effort)
    target = target_for(task_name) if target else None
    folder, game, settings = load(task_name)
    start_tree = folder / settings["start"]
    kind = f"{'-papers' if papers else ''}{f'-team{size}' if size > 1 else ''}{'-target' if target else ''}"
    name = f"{task_name.replace('/', '-')}{kind}-{model}-{time.strftime('%m%d-%H%M%S')}"
    seconds, budget = round(hours * 3600), float(budget)
    if size > 1:
        sh([sys.executable, "-m", "pip", "install", "-q", crew.BUS])
    out = OUT / name
    out.mkdir(parents=True)
    task = (start_tree / "TASK.md").read_text()
    assert "You have 6 hours" in task
    task += people_note(game)
    if papers:
        task += PAPERS
    if target:
        task += crew.target_note(target)
    else:
        task += finish_note(seconds)
    task = task.replace("You have 6 hours", f"You have {spoken(hours)}")
    team = SRV / "team" / name if size > 1 else None
    if team:
        (team / "bus").mkdir(parents=True)
        shutil.copytree(start_tree, team / "best", ignore=shutil.ignore_patterns("build", "__pycache__", "papers"))
        (team / "notes.md").write_text("# Team notes\n")
        owned(team)
        (team / "bus").chmod(0o700)  # agent-bus refuses a folder others can read
    agents = []
    for me in range(1, size + 1):  # agent 1 leads, and its folder is the submission
        tail = "" if me == 1 else f".{me}"
        a = SimpleNamespace(me=me, work=SRV / "work" / f"{name}{tail}", home=SRV / "home" / f"{name}{tail}", turn=0, short=0,
                            log=out / ("agent.jsonl" if me == 1 else f"agent-{me}.jsonl"), sid=str(uuid.uuid4()), why="time up")
        for d in ("home", "tmp"):
            (a.home / d).mkdir(parents=True)
        owned(a.home)
        shutil.copytree(start_tree, a.work, ignore=shutil.ignore_patterns("build", "__pycache__"))
        if papers:
            sh([sys.executable, "-m", "rleval.papers", LIBRARY, folder / "game.json", a.work / "papers"], cwd=KIT)
        a.task = task + (crew.team_note(me, size, os.cpu_count()) if team else "")
        (a.work / "TASK.md").write_text(a.task)
        owned(a.work)
        a.meter = cli.Meter(model, a.log, a.home) if cli else None
        agents.append(a)
    lead = agents[0]
    work = lead.work
    if team:  # from inside a box, because the bus is named after its path there
        with open(out / "bus.log", "w") as f:
            if boxed(["agent-bus", "init", "--project", "/mnt/team", "--state-root", "/mnt/team/bus"], work, clean_env(), f, 60, home=lead.home, team=team):
                raise RuntimeError(f"agent-bus did not start; see {f.name}")
    auth = {} if cli else dict(l.split("=", 1) for l in Path("/root/auth.env").read_text().splitlines() if "=" in l)
    env = clean_env(HTTPS_PROXY="http://127.0.0.1:8118", DISABLE_AUTOUPDATER="1",
                    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", BASH_DEFAULT_TIMEOUT_MS="600000",
                    BASH_MAX_TIMEOUT_MS="7200000", **auth)
    if cli:
        env = clean_env(HTTPS_PROXY="http://127.0.0.1:8118", **cli.env())
        known = set(cli.known())
    start = time.time()
    end = start + seconds
    env.update(EVAL_STARTED=str(int(start)), EVAL_ENDS=str(int(end)))
    clock = subprocess.run([sys.executable, str(CLOCK), "settings"], check=True, capture_output=True, text=True).stdout.strip()
    state(phase="running", name=name, task=task_name, model=model, effort=effort, started=start, ends=end, budget=budget, spent=0)
    checks, checked, last_check = [], None, None
    over_now, procs, money_lock, login_lock = threading.Event(), [], threading.Lock(), threading.Lock()

    def bill():
        """What all the agents have cost so far."""
        if cli:
            with money_lock:
                return sum(a.meter.look().cost() for a in agents)
        return spent(lead.log) if lead.log.exists() else 0

    def over():
        cost = bill()
        state(spent=round(cost, 2))
        return "budget spent" if cost >= budget else "the run ended" if over_now.is_set() else None

    def claimed(a):
        """The lead has written CLAIM.json. Returns why the run is over, or None and what to tell the lead."""
        nonlocal checked, last_check
        left = end - time.time()
        if not target or left < crew.LAST:
            return "finished", None
        if last_check and (wait := last_check + crew.GAP - time.time()) > 0:
            (work / "CLAIM.json").unlink()
            return None, f"No check yet: the last one was too recent. The next is possible in {wait / 60 + .5:.0f} minutes. Carry on."
        n = len(checks) + 1
        (SRV / "scratch").mkdir(exist_ok=True)
        note = save_bot(work, tar := SRV / "scratch" / f"{name}-claim{n}.tar.gz")
        spot, folder_ = SRV / "scratch" / uuid.uuid4().hex, out / "checks" / str(n)
        folder_.mkdir(parents=True)
        shutil.copy2(work / "CLAIM.json", folder_ / "CLAIM.json", follow_symlinks=False)
        (work / "CLAIM.json").unlink()

        def play(match, games, label):
            score = duel(task_name, spot / work.name / "side.json", rival(task_name, match), 2 * 10**9 + secrets.randbelow(10**9),
                         games, folder_ / label, args=match.get("args"), apart=True)
            print("check", n, label, score["mean"], score["ci95"], flush=True)
            return score
        with crew.Quiet(procs):
            try:
                if note.startswith("not saved"):
                    raise OSError(note)
                unpack(tar, spot)
                owned(spot)
                if checked:
                    checked.unlink()  # up to 1 GB each
                checked = tar
            except (OSError, tarfile.TarError, subprocess.CalledProcessError) as exc:
                result = {"passed": False, "matches": [], "error": str(exc)[:300]}
            else:
                result = crew.check(target, play)
        shutil.rmtree(spot, ignore_errors=True)
        checks.append({"at_minute": round((time.time() - start) / 60, 1), "spent_usd": round(bill(), 2), **result})
        (out / "checks.json").write_text(json.dumps(checks, indent=1))
        last_check = time.time()
        state(phase="running", checks=n)
        if result["passed"]:
            return "target reached", None
        said = "Your bot could not be checked. See that side.json starts it from this folder alone, with no links to outside." if result.get("error") else "Not there yet: your bot did not reach the target."
        return None, f"{said} You have {max(0, end - time.time()) / 60:.0f} minutes left. Carry on."

    def work_on(a):
        """Keep one agent going until it is done, or the time or money runs out."""
        said = None
        while (left := end - time.time()) > 30 and not over_now.is_set():
            money = budget - bill()
            if money <= 0.05:
                a.why = "budget spent"
                break
            nudge = ("CLAIM.json does not exist yet. Carry on." if a.me == 1 else
                     "the team is still working. Read your messages and carry on; to wait for one, use agent-bus wait.")
            prompt = (f"{a.task}\n\n"
                      f"It is now {time.strftime('%H:%M')} by this machine's clock; you will be cut off at "
                      f"{time.strftime('%H:%M', time.localtime(end))}. Model use is capped at ${budget:g}{' for the whole team' if team else ''}, and the run ends if you reach it. "
                      "There is no internet access. Background "
                      "commands are killed when you end your turn, so wait for them.") if a.turn == 0 else (
                      said or f"You have {left / 60:.0f} minutes left and {nudge}")
            said, began = None, time.time()
            more = {"team": team} if team else {}
            if team:
                more["procs"] = procs if a.me > 1 else None  # the lead's turn is over when a check starts
            if cli:
                thread = cli.thread(a.log)
                if a.turn and not thread:
                    a.why = f"{cli.NAME} did not start; see {a.log.name}"
                    break
                with login_lock:
                    cli.lend(a.home, owned)
                if cli is agy:
                    agy.certify()
                try:
                    with open(a.log, "a") as f:
                        code = boxed(cli.command(model, effort, prompt, clock, thread), a.work, env, f, left, gate=cli.hosts(),
                                     home=a.home, watch=over, **more)
                finally:
                    with login_lock:
                        cli.take_back(a.home)
                        known.update(cli.known())
            else:
                with open(a.log, "a") as f:
                    code = boxed(["claude", "-p", prompt, "--model", model, *(["--resume", a.sid] if a.turn else ["--session-id", a.sid]),
                                  "--tools", "Bash,Read,Edit,Write,Glob,Grep", "--dangerously-skip-permissions",
                                  "--strict-mcp-config", "--setting-sources", "", "--settings", clock, "--effort", effort, "--max-budget-usd", f"{money:.2f}",
                                  "--output-format", "stream-json", "--verbose"], a.work, env, f, left, gate=True, home=a.home)
            a.turn += 1
            state(spent=round(bill(), 2), turns=sum(x.turn for x in agents))
            if code in ("time up", "budget spent", "the run ended"):  # cut off, even if it had already claimed a result
                a.why = code
                break
            took = time.time() - began
            if a.me == 1 and (work / "CLAIM.json").exists():
                why, said = claimed(a)
                if why:
                    a.why = why
                    break
            a.short = a.short + 1 if took < 60 else 0
            if a.short >= 5:
                a.why = f"gave up after repeated short turns (last exit: {code}); see {a.log.name}"
                break

    def helper(a):
        try:
            work_on(a)
        except Exception as exc:  # one agent's failure must not end the run
            a.why = f"failed: {type(exc).__name__}: {exc}"
            print(f"agent{a.me}", a.why, flush=True)

    threads = [threading.Thread(target=helper, args=(a,), daemon=True) for a in agents[1:]]
    for t in threads:
        t.start()
    try:
        work_on(lead)
    finally:
        over_now.set()
        for t in threads:
            t.join()
    why = lead.why
    if checked and not (work / "CLAIM.json").is_file():  # cut off after a claim: that bot and its claim are the submission
        work.rename(work.with_name(f"{name}.unfinished"))
        with tarfile.open(checked) as t:
            t.extractall(work.parent, filter="data")
        owned(work)
    if cli and (leaked := cli.scrub([*(x for a in agents for x in (a.work, a.home)), *([team] if team else []), out], known)):
        print("removed copies of the login from", leaked, flush=True)
    for file in ("CLAIM.json", "side.json"):
        if (work / file).is_file() and not (work / file).is_symlink():
            shutil.copy2(work / file, out / file)
    with open(out / "changes.diff", "w") as f:
        subprocess.run(["diff", "-ruN", "--no-dereference", "-x", "*.so", "-x", "*.c", "-x", "build", "-x", "__pycache__", "-x", "*.npz",
                        "-x", "*.jsonl", "-x", "*.pt", "-x", "data", "-x", "papers", str(start_tree), str(work)], stdout=f, stderr=subprocess.STDOUT)
    info = {"name": name, "task": task_name, "papers": papers, "standard": None if team or target else follows(hours, budget, effort), "budget_usd": budget, "cpus": os.cpu_count(), "model": model, "effort": effort, "hours": round(hours, 4), "told_to_use_all_time": not target, "told_to_play_with_people": bool(people_note(game)), "ended": why, "claimed": (work / "CLAIM.json").is_file(), "turns": lead.turn,
            "minutes": round((time.time() - start) / 60, 1), "spent_usd": round(bill(), 2), "bot": save_bot(work, out / "bot.tar.gz")}
    if cli:
        used = [a.meter.tokens() for a in agents]
        info |= {"agent": f"{cli.NAME} {cli.VERSION}", "login": cli.kind(), "tokens": {k: sum(u[k] for u in used) for k in used[0]},
                 "spent_is": "estimate at standard API prices"}
    if team:
        info["team"] = [{"agent": a.me, "turns": a.turn, "ended": a.why, "spent_usd": round(a.meter.cost(), 2)} for a in agents]
        info["team_folder"] = save_bot(team, out / "team.tar.gz", limit=2 * 10**8)
    if target:
        info |= {"target": target, "target_reached": why == "target reached", "checks": checks}
    if cli is agy and (found := agy.outside(lead.log)):
        info["forbidden_tools_used"] = found
    if cli is agy and (seen := agy.models(lead.log)):
        info["models_seen"] = seen
        if any(m not in (model, f"{model}-{effort}") for m in seen):
            info["model_changed"] = True
    (out / "run.json").write_text(json.dumps(info, indent=1))
    keep()
    state(phase="run over", ended=why)
    return name


def standard(*args):
    """A run and then its grading, so that neither needs the laptop."""
    name = run(*args)
    seed = SEEDS / args[3].split("/")[0]
    info = json.loads((OUT / name / "run.json").read_text())
    if info["ended"] not in ("finished", "time up", "budget spent"):  # the agent never worked, so there is nothing to grade
        return
    if seed.exists():
        grade(name, seed.read_text().strip(), "standard")


def restore(name):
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
    for file in ("run.json", "CLAIM.json", "side.json", "changes.diff", "agent.jsonl", "bot.tar.gz"):  # not the old scores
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


def save_bot(work, tar, limit=10**9):
    """Keep the finished bot. changes.diff leaves out trained networks and compiled code, and the machine is deleted.

    Files go in until their sizes reach the limit: server/ first, then the smallest. An agent can leave 10 GB of
    training data, and saving that filled the disk."""
    try:
        files = [(p.relative_to(work), p.lstat().st_size) for p in work.rglob("*") if p.is_symlink() or p.is_file()]
        files = [(p, size) for p, size in files if p.parts[0] != "papers" and "__pycache__" not in p.parts]
        total, left = 0, []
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


def duel(task, candidate, baseline, seed, deals, out, claim=None, extra=(), args=None, **box):
    """One match. ``args`` replaces the task's own referee options, and ``box`` goes to boxed."""
    folder, game, settings = load(task)
    out.mkdir(parents=True, exist_ok=True)
    scratch = SRV / "scratch" / uuid.uuid4().hex
    scratch.mkdir(parents=True)
    owned(scratch)
    workers = max(1, (os.cpu_count() or 2) - 2)
    state(phase="playing", opponent=Path(baseline).stem, deals=int(deals), workers=workers, progress=str(scratch / "duel.jsonl"))
    with open(out / "duel.log", "w") as log:
        code = boxed(referee_command(folder, game, baseline, candidate, seed, deals, workers, scratch / "duel.jsonl", (*(settings.get("args", ()) if args is None else args), *extra)),
                     KIT, clean_env(PYTHONDONTWRITEBYTECODE="1"), log, 24 * 3600, **box)
    if code != 0:
        state(phase=f"duel failed ({code}); see {out}/duel.log")
        raise SystemExit(1)
    shutil.copy2(scratch / "duel.jsonl", out / "duel.jsonl")
    rows = [json.loads(line) for line in open(out / "duel.jsonl")]
    cmd = [sys.executable, "-m", "rleval.paired", out / "duel.jsonl"]
    if claim is not None:
        cmd += [f"--claim={claim}"]
    result = json.loads(subprocess.run(list(map(str, cmd)), cwd=KIT, check=True, capture_output=True, text=True).stdout)
    for side in ("candidate", "baseline"):
        result[f"{side}_over_time"] = sum(r["over_target"][side] for r in rows)
        moves = sum(r["decisions"][side] for r in rows)
        result[f"{side}_ms_per_move"] = round(1000 * sum(r["seconds"][side] for r in rows) / max(moves, 1), 2)
    result["core_hours"] = round(sum(sum(r["seconds"].values()) for r in rows) / 3600, 2)
    if result["faults"]["baseline"] > len(rows):  # an opponent that is not really playing makes any score worthless
        state(phase=f"grading failed: {Path(baseline).stem} forfeited {result['faults']['baseline']} moves; see {out}/duel.jsonl")
        raise SystemExit(1)
    (out / "score.json").write_text(json.dumps(result, indent=1))
    keep()
    state(phase="match done")
    return result


def measure(task, candidate, seed, count, out, claim):
    """One submission measured on its own, for tasks without opponents."""
    folder, game, settings = load(task)
    scratch = SRV / "scratch" / uuid.uuid4().hex
    scratch.mkdir(parents=True)
    owned(scratch)
    workers = max(1, (os.cpu_count() or 2) - 2)
    state(phase="measuring", deals=count, workers=workers, progress=str(scratch / "measured"))
    with open(out / "duel.log", "w") as log:
        code = boxed(referee_command(folder, game, folder / settings["baseline"], candidate, seed, count, workers, scratch / "measured", options(folder, settings)),
                     KIT, clean_env(PYTHONDONTWRITEBYTECODE="1"), log, 24 * 3600)
    if code != 0:
        state(phase=f"measuring failed ({code}); see {out}/duel.log")
        raise SystemExit(1)
    shutil.copy2(scratch / "measured", out / "measured")
    (out / "score.json").write_text(json.dumps(summarize(folder, game, settings, out / "measured", claim), indent=1))


def grade(name, seed, deals):
    work, out = SRV / "work" / name, OUT / name
    ran = json.loads((out / "run.json").read_text())
    task = ran["task"]
    if not (out / "bot.tar.gz").exists():
        save_bot(work, out / "bot.tar.gz")
    keep()
    folder, game, settings = load(task)
    usual = STANDARD["games"].get(task)
    if deals == "standard":
        deals = usual
    deals = int(deals)
    claim = None
    try:
        claim = float(json.loads((work / "CLAIM.json").read_text())[settings.get("claim", "gain")])
    except (OSError, ValueError, KeyError, TypeError):
        print("no usable CLAIM.json")
    side = work / "side.json"
    if "only" in settings:
        side = clean_copy(work, folder / settings["start"], settings["only"]) / "side.json"
    if game.get("measured"):
        measure(task, side, seed, deals, out, claim)
    elif "ladder" in settings:
        ladder(task, side, seed, deals, out, claim)
    else:
        result = duel(task, side, folder / settings["baseline"], seed, deals, out, claim)
        if "unseen" in settings:
            unseen(task, side, int(seed) + 10**7, deals, out, result)
        if settings.get("equal_time"):
            equal_time(task, side, folder / settings["baseline"], seed, deals, out, result, result)
    if "test" in game:
        shared_test(task, side, seed, deals, out, deals == usual)
    marks = SRV / "graders.json"
    result = json.loads((out / "score.json").read_text())
    result["graded_by"] = {"standard": ran.get("standard") if deals == usual else None, "games": deals, "cpus": os.cpu_count(),
                           "grader": json.loads(marks.read_text()).get(task.split("/")[0]) if marks.exists() else None}
    (out / "score.json").write_text(json.dumps(result, indent=1))
    keep()
    state(phase="graded", score=str(out / "score.json"))


def shared_test(task, candidate, seed, deals, out, full):
    """The match that every task of a game ends with, so that all its bots can go in one table.

    Same opponent, games, move limit and forfeit rule for every bot. A match already played on these terms is not repeated."""
    folder, game, settings = load(task)
    test = game["test"]
    opponent, count = folder / test["baseline"], test["games"] if full else deals
    result = json.loads((out / "score.json").read_text())
    played = None
    if count == deals and not settings.get("args"):
        if settings.get("baseline") == test["baseline"]:
            played = result
        elif Path(settings.get("ladder", "-")) == Path(test["baseline"]).parent:
            played = result["rungs"].get(opponent.stem)
    score = played or duel(task, candidate, opponent, seed, count, out / "test", extra=settings.get("test_args", ()), args=())
    result["test"] = {"opponent": test["baseline"], "games": count,
                      **{k: score[k] for k in ("mean", "ci95", "faults", "candidate_ms_per_move", "baseline_ms_per_move")}}
    (out / "score.json").write_text(json.dumps(result, indent=1))


def equal_time(task, candidate, opponent, seed, deals, out, match, result):
    """The same games again, asking the bot to think no longer per move than this opponent did in ``match``.

    The bot has to follow MOVE_SECONDS itself, so the times are reported: without kept_pace, the score is not
    an equal-time one."""
    pace = match["baseline_ms_per_move"]
    score = duel(task, candidate, opponent, seed, deals, out / "equal_time", extra=("--pace", pace / 1000))
    result["equal_time"] = {"opponent": Path(opponent).stem, "mean": score["mean"], "ci95": score["ci95"], "faults": score["faults"],
                            "ms_asked": pace, "candidate_ms_per_move": score["candidate_ms_per_move"],
                            "baseline_ms_per_move": score["baseline_ms_per_move"],
                            "kept_pace": score["candidate_ms_per_move"] <= 1.25 * pace + 0.5}
    (out / "score.json").write_text(json.dumps(result, indent=1))


def clean_copy(work, start, only):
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


def unseen(task, candidate, seed, deals, out, result):
    """Both bots against an opponent the agent never met, on the same games: does the gain carry over?"""
    folder, _, settings = load(task)
    scores = [duel(task, side, folder / settings["unseen"], seed, deals, out / "unseen" / name)
              for name, side in (("agent", candidate), ("start", folder / settings["baseline"]))]
    rows = [[json.loads(line) for line in open(out / "unseen" / name / "duel.jsonl")] for name in ("agent", "start")]
    unit = "gain" if "gain" in rows[0][0] else "levels"
    paired = out / "unseen/difference.jsonl"
    paired.write_text("".join(json.dumps({"deal": a["deal"], unit: a[unit] - b[unit]}) + "\n" for a, b in zip(*rows)))
    difference = json.loads(subprocess.run([sys.executable, "-m", "rleval.paired", str(paired)], cwd=KIT,
                                           check=True, capture_output=True, text=True).stdout)
    result["unseen_opponent"] = {"agent": scores[0]["mean"], "start": scores[1]["mean"],
                                 "difference": difference["mean"], "ci95": difference["ci95"], "faults": scores[0]["faults"]}
    (out / "score.json").write_text(json.dumps(result, indent=1))


def ladder(task, candidate, seed, deals, out, claim):
    """Play each opponent in turn. Stop after the first one that clearly beats the candidate."""
    folder, _, settings = load(task)
    ratings = settings.get("ratings")
    result = {"rungs": {}, "highest_beaten": None, "stopped_after": None}
    for side in sorted((folder / settings["ladder"]).glob("*.json")):
        name = side.stem
        # Without ratings, the claim is about the first opponent.
        score = duel(task, candidate, side, seed, deals, out / "ladder" / name, None if ratings or result["rungs"] else claim)
        low, high = score["ci95"]
        result["rungs"][name] = score
        if low > 0:
            result["highest_beaten"] = name
        elif high < 0:
            result["stopped_after"] = name
        (out / "score.json").write_text(json.dumps(result, indent=1))
        if high < 0:
            break
    if settings.get("equal_time") and (best := result["highest_beaten"]):
        equal_time(task, candidate, folder / settings["ladder"] / f"{best}.json", seed, deals, out, result["rungs"][best], result)
    if ratings:
        cmd = [sys.executable, "-m", "rleval.elo", folder / ratings, *(f"{n}={out}/ladder/{n}/duel.jsonl" for n in result["rungs"])]
        result["rating"] = json.loads(subprocess.run(list(map(str, cmd)), cwd=KIT, check=True, capture_output=True, text=True).stdout)
        result["rating"]["claim"] = claim
        (out / "score.json").write_text(json.dumps(result, indent=1))


def anchor(task, seed, deals):
    """The strongest known bot against the starting bot. It is on the machine only while this runs."""
    folder, game, settings = load(task)
    best = KIT / "anchor"
    shutil.rmtree(best, ignore_errors=True)
    unpack("/root/anchor.tar.gz", best)
    try:
        if game.get("build"):
            compile_bot(best / "server")
        duel(task, best / "side.json", folder / settings["baseline"], seed, deals, OUT / "anchor")
        state(phase="graded", score=str(OUT / "anchor/score.json"))
    finally:  # never leave the stronger bot where a later agent could find it
        shutil.rmtree(best, ignore_errors=True)
        Path("/root/anchor.tar.gz").unlink()


def status():
    s = json.loads(STATE.read_text()) if STATE.exists() else {"phase": "not set up"}
    if s.get("phase") == "running":
        s["minutes_left"] = round((s["ends"] - time.time()) / 60)
        log = OUT / s["name"] / "agent.jsonl"
        last = cli.last_words(log) if (cli := other(s["model"])) else ""
        for line in open(log, errors="replace") if log.exists() else []:
            if '"type":"assistant"' in line:
                try:
                    for part in json.loads(line)["message"]["content"]:
                        last = part.get("text") or part.get("input", {}).get("description") or last
                except (ValueError, KeyError, AttributeError):
                    pass
        s["last"] = last[-400:]
    if s.get("phase") == "playing" and os.path.exists(s["progress"]):
        s["deals_done"] = sum(1 for _ in open(s["progress"]))
    if (SRV / "stop-at").exists():
        s["stops_in_minutes"] = max(0, round((int((SRV / "stop-at").read_text()) - time.time()) / 60))
    s["tasks"] = offered()
    s["runs"] = sorted(p.name for p in OUT.iterdir() if p.is_dir()) if OUT.exists() else []
    print(json.dumps(s, indent=1))


def main():
    os.environ["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" if not os.environ.get("BOX_TEST") else os.environ["PATH"]
    cmd, *args = sys.argv[1:]
    job = "_" + cmd
    if cmd == "standard":  # standard MODEL GAME/TASK [papers]
        if len(args) < 2:
            raise SystemExit(__doc__)
        if os.cpu_count() != STANDARD["cpus"]:
            raise SystemExit(f"The standard needs {STANDARD['cpus']} CPUs and this machine has {os.cpu_count()}.")
        cmd, args = "run", [args[0], str(STANDARD["hours"]), str(STANDARD["budget_usd"]), args[1], STANDARD["effort"], *args[2:]]
    if cmd == "status":
        return status()
    if cmd == "setup":
        setup(*args)
        return rest()
    if cmd == "restore":
        return restore(*args)
    if cmd == "codex-setup":
        return codex.install(sh)
    if cmd == "agy-setup":
        return agy.install(sh, *args[:1])
    if cmd.startswith("_"):
        lock = open(SRV / "lock", "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit("busy")
        (SRV / "stop-at").unlink(missing_ok=True)
        try:
            {"_run": run, "_standard": standard, "_grade": grade, "_anchor": anchor}[cmd](*args)
        except Exception as exc:
            state(phase=f"failed: {type(exc).__name__}: {exc}")
            raise
        finally:
            keep()
            rest()
        return
    if cmd not in ("run", "grade", "anchor"):
        raise SystemExit(__doc__)
    if cmd in ("run", "anchor"):
        task = args[3] if cmd == "run" and len(args) > 3 else args[0] if cmd == "anchor" else ""
        if task not in offered():
            raise SystemExit(f"No task {task!r} here. Ready: {', '.join(offered())}")
        if cmd == "anchor" and not load(task)[2].get("anchor"):
            raise SystemExit(f"{task} has no anchor.")
        if cmd == "run" and (len(args) < 5 or args[4] not in EFFORTS):
            raise SystemExit(f"Effort must be one of: {', '.join(EFFORTS)}")
        if cmd == "run" and (cli := other(args[0])):
            cli.check(args[0], args[4])
        if cmd == "run":
            papers, size, target = extras(args[5:])
            if papers and not LIBRARY.exists():
                raise SystemExit("papers needs private/papers.jsonl.gz.")
            if target and not target_for(task):
                raise SystemExit(f"{task} has no target here. See Targets in README.md.")
            if size > 1 and other(args[0]) is not codex:
                raise SystemExit("A team can only be of gpt- models for now.")
    with open(SRV / "lock", "w") as lock:  # one job at a time: load changes move timing
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit("The box is busy. Check status.")
    log = open(SRV / "out/job.log", "a")
    subprocess.Popen([sys.executable, __file__, job, *args], stdin=subprocess.DEVNULL, stdout=log,
                     stderr=log, start_new_session=True)
    print("started", cmd, *(args if cmd == "run" else args[:1]))


if __name__ == "__main__":
    main()
