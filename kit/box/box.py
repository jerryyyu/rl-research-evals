"""Runs on the Fly machine. The laptop script calls it; you should not need to.

setup | run MODEL HOURS BUDGET [TASK] | grade NAME SEED DEALS | anchor SEED DEALS | status
"""
import fcntl, json, os, shutil, subprocess, sys, tarfile, time, uuid
from pathlib import Path

KIT, SRV = Path("/opt/kit"), Path("/srv")
BASE, OUT, STATE = KIT / "base/E1", SRV / "out", SRV / "state.json"
START = {"improve": BASE, "scratch": KIT / "base/S1", "catan": KIT / "base/C1",
         "catan-improve": KIT / "base/I1", "catan-value": KIT / "base/V1",
         "go": KIT / "base/G1"}
SCRATCH_RULES = ["--fallback", "rleval.random_bot:RandomBot", "--target", "1", "--limit", "2"]
CLOCK = Path("/opt/rl-clock/clock.py")  # outside the kit, which the agent cannot see
CLAUDE_VERSION = "2.1.358"
UID = 1500


def sh(cmd, **kw):
    print("+", cmd if isinstance(cmd, str) else " ".join(map(str, cmd)), flush=True)
    subprocess.run(cmd, shell=isinstance(cmd, str), check=True, **kw)


def state(**kw):
    old = json.loads(STATE.read_text()) if STATE.exists() else {}
    old.update(kw)
    STATE.write_text(json.dumps(old, indent=1))


def compile_bot(server):
    sh([sys.executable, "setup.py", "-q", "build_ext", "--inplace"], cwd=server)


def unpack(tar, dest):
    dest.mkdir(parents=True)
    with tarfile.open(tar) as t:
        t.extractall(dest, filter="data")


def setup():
    if not os.environ.get("BOX_TEST"):
        sh("apt-get update -qq && apt-get install -y -qq iproute2 procps nodejs npm ripgrep >/dev/null")
        sh([sys.executable, "-m", "pip", "install", "-q", "numpy", "cython", "setuptools"])
        sh([sys.executable, "-m", "pip", "install", "-q", "torch", "--index-url", "https://download.pytorch.org/whl/cpu"])
        sh(["npm", "install", "-g", "--silent", f"@anthropic-ai/claude-code@{CLAUDE_VERSION}"])
        sh(["useradd", "-m", "-u", str(UID), "agent"])
    OUT.mkdir(parents=True, exist_ok=True)
    CLOCK.parent.mkdir(exist_ok=True)
    shutil.copy2(KIT / "rleval/clock.py", CLOCK)
    CLOCK.chmod(0o644)
    # The private starters are optional: without them only the Go task is there.
    if not (KIT / "base").exists():
        unpack(KIT / "private/base.tar.gz", KIT / "base") if (KIT / "private/base.tar.gz").exists() else (KIT / "base").mkdir()
    if (KIT / "private/ladder").exists():  # beside base, which its side files point to
        shutil.copytree(KIT / "private/ladder", KIT / "ladder", dirs_exist_ok=True)
    if BASE.exists():
        compile_bot(BASE / "server")
    if not START["go"].exists():
        shutil.copytree(KIT / "go/start", START["go"])
        (START["go"] / "rleval").mkdir()
        for name in ("__init__", "duel", "paired", "elo", "go9", "go_match", "go_worker", "go_random_bot"):
            shutil.copy2(KIT / f"rleval/{name}.py", START["go"] / "rleval")
        shutil.copy2(KIT / "rleval/go9.py", START["go"] / "server")
    try:
        sh(["bash", KIT / "go/get_engines.sh"])
        for side in sorted((KIT / "go/ladder").glob("*.json")):  # every opponent must start and play here
            check = Path(f"/tmp/check-{uuid.uuid4().hex}.jsonl")
            sh([sys.executable, "-m", "rleval.go_match", "--baseline", side, "--candidate", START["go"] / "random.json",
                "--seed0", "1", "--pairs", "1", "--out", check], cwd=START["go"])
            if json.loads(check.read_text())["faults"]["baseline"]:
                raise RuntimeError(f"{side.stem} does not play properly here")
    except (subprocess.CalledProcessError, RuntimeError) as exc:
        print(f"THE GO TASK IS OFF, the others still work: {exc}", flush=True)
        shutil.rmtree(START["go"])
    sh(["claude", "--version"])
    sh([sys.executable, "-c", "import torch; print('torch', torch.__version__, 'cpus', torch.get_num_threads())"],
       cwd=KIT)
    state(phase="ready")


def boxed(cmd, cwd, env, log, limit, gate=False, home=None):
    """Run as an unprivileged user in fresh process and network namespaces. Everything the command
    started dies with it. With gate, the model API is reachable; without it, nothing is.

    With home (an agent's run), cwd appears as /mnt/bot and home holds its HOME and /tmp. The kit,
    the opponents and every other run are hidden."""
    sock = "/run/gate.sock"
    front = f"{sys.executable} {KIT}/box/gate.py inner {sock} & sleep 1; " if gate else ""
    hide = ("set -e; mount --make-rprivate /; mkdir -p /mnt/bot; "
            f"mount --bind {cwd} /mnt/bot; mount --bind {home}/home /home/agent; mount --bind {home}/tmp /tmp; "
            f"for d in {KIT} {SRV}; do mount -t tmpfs -o mode=755 none $d; done; cd /mnt/bot; ") if home else ""
    inner = f'ip link set lo up; {front}{hide}exec setpriv --reuid {UID} --regid {UID} --clear-groups --no-new-privs "$@"'
    full = ["unshare", "--net", "--mount", "--pid", "--fork", "--kill-child", "--mount-proc",
            "bash", "-c", inner, "x", *map(str, cmd)]
    outer = None
    try:
        if gate:
            outer = subprocess.Popen([sys.executable, KIT / "box/gate.py", "outer", sock],
                                     stdout=open(OUT / "gate.log", "a"), stderr=subprocess.STDOUT)
            time.sleep(1)
        proc = subprocess.Popen(full, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT)
        try:
            return proc.wait(limit)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            return "time up"
    finally:
        if outer:
            outer.kill()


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


def run(model, hours, budget, task_name="improve"):
    start_tree = START[task_name]
    name = f"{task_name}-{model}-{time.strftime('%m%d-%H%M%S')}"
    seconds, budget = float(hours) * 3600, float(budget)
    work, out = SRV / "work" / name, OUT / name
    out.mkdir(parents=True)
    home = SRV / "home" / name
    for d in ("home", "tmp"):
        (home / d).mkdir(parents=True)
    owned(home)
    shutil.copytree(start_tree, work, ignore=shutil.ignore_patterns("build", "__pycache__"))
    task = (work / "TASK.md").read_text()
    assert "You have 6 hours" in task
    (work / "TASK.md").write_text(task.replace("You have 6 hours", f"You have {float(hours):g} hours"))
    owned(work)
    auth = dict(l.split("=", 1) for l in Path("/root/auth.env").read_text().splitlines() if "=" in l)
    env = clean_env(HTTPS_PROXY="http://127.0.0.1:8118", DISABLE_AUTOUPDATER="1",
                    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", BASH_DEFAULT_TIMEOUT_MS="600000",
                    BASH_MAX_TIMEOUT_MS="7200000", **auth)
    start = time.time()
    end, sid, log, turn = start + seconds, str(uuid.uuid4()), out / "agent.jsonl", 0
    env.update(EVAL_STARTED=str(int(start)), EVAL_ENDS=str(int(end)))
    clock = subprocess.run([sys.executable, str(CLOCK), "settings"], check=True, capture_output=True, text=True).stdout.strip()
    state(phase="running", name=name, task=task_name, model=model, started=start, ends=end, budget=budget, spent=0)
    why = "time up"
    short = 0
    while (left := end - time.time()) > 30:
        money = budget - (spent(log) if log.exists() else 0)
        if money <= 0.05:
            why = "budget spent"
            break
        prompt = (f"{task.replace('You have 6 hours', f'You have {float(hours):g} hours')}\n\n"
                  f"It is now {time.strftime('%H:%M')} by this machine's clock; you will be cut off at "
                  f"{time.strftime('%H:%M', time.localtime(end))}. Model use is capped at ${budget:g}, and the run ends if you reach it. "
                  "There is no internet access. Background "
                  "commands are killed when you end your turn, so wait for them.") if turn == 0 else (
                  f"You have {left / 60:.0f} minutes left and CLAIM.json does not exist yet. Carry on.")
        began = time.time()
        with open(log, "a") as f:
            code = boxed(["claude", "-p", prompt, "--model", model, *(["--resume", sid] if turn else ["--session-id", sid]),
                          "--tools", "Bash,Read,Edit,Write,Glob,Grep", "--dangerously-skip-permissions",
                          "--strict-mcp-config", "--setting-sources", "", "--settings", clock, "--max-budget-usd", f"{money:.2f}",
                          "--output-format", "stream-json", "--verbose"], work, env, f, left, gate=True, home=home)
        turn += 1
        state(spent=round(spent(log), 2), turns=turn)
        if (work / "CLAIM.json").exists():
            why = "finished"
            break
        short = short + 1 if time.time() - began < 60 else 0
        if short >= 5:
            why = f"gave up after repeated short turns (last exit: {code}); see agent.jsonl"
            break
    for keep in ("CLAIM.json", "side.json"):
        if (work / keep).is_file() and not (work / keep).is_symlink():
            shutil.copy2(work / keep, out / keep)
    with open(out / "changes.diff", "w") as f:
        subprocess.run(["diff", "-ruN", "--no-dereference", "-x", "*.so", "-x", "*.c", "-x", "build", "-x", "__pycache__", "-x", "*.npz",
                        "-x", "*.jsonl", "-x", "*.pt", "-x", "data", str(start_tree), str(work)], stdout=f, stderr=subprocess.STDOUT)
    info = {"name": name, "task": task_name, "model": model, "hours": float(hours), "ended": why, "turns": turn,
            "minutes": round((time.time() - start) / 60, 1), "spent_usd": round(spent(log), 2)}
    (out / "run.json").write_text(json.dumps(info, indent=1))
    state(phase="run over", ended=why)


def duel(candidate, seed, deals, out, claim=None, baseline=BASE / "side.json", extra=(), game="shengji"):
    out.mkdir(parents=True, exist_ok=True)
    scratch = SRV / "scratch" / uuid.uuid4().hex
    scratch.mkdir(parents=True)
    owned(scratch)
    workers = max(1, (os.cpu_count() or 2) - 2)
    rules = {"catan": START["catan"], "go": START["go"], "shengji": BASE}[game]
    module, count = {"catan": ("catan_table", "--boards"), "go": ("go_match", "--pairs"), "shengji": ("duel", "--deals")}[game]
    referee = [] if game == "go" else ["--referee", rules / "server"]
    state(phase="playing", opponent=Path(baseline).stem, deals=int(deals), workers=workers, progress=str(scratch / "duel.jsonl"))
    with open(out / "duel.log", "w") as log:
        code = boxed([sys.executable, "-m", f"rleval.{module}", *referee, "--baseline", baseline,
                      "--candidate", candidate, "--seed0", seed, count, deals, "--workers", workers,
                      "--out", scratch / "duel.jsonl", *extra], rules, clean_env(PYTHONDONTWRITEBYTECODE="1"), log, 24 * 3600)
    if code != 0:
        state(phase=f"duel failed ({code}); see {out}/duel.log")
        raise SystemExit(1)
    shutil.copy2(scratch / "duel.jsonl", out / "duel.jsonl")
    rows = [json.loads(line) for line in open(out / "duel.jsonl")]
    cmd = [sys.executable, "-m", "rleval.paired", out / "duel.jsonl"]
    if claim is not None:
        cmd += [f"--claim={claim}"]
    result = json.loads(subprocess.run(list(map(str, cmd)), cwd=rules, check=True, capture_output=True, text=True).stdout)
    for side in ("candidate", "baseline"):
        result[f"{side}_over_time"] = sum(r["over_target"][side] for r in rows)
    result["core_hours"] = round(sum(sum(r["seconds"].values()) for r in rows) / 3600, 2)
    if result["faults"]["baseline"] > len(rows):  # an opponent that is not really playing makes any score worthless
        state(phase=f"grading failed: {Path(baseline).stem} forfeited {result['faults']['baseline']} moves; see {out}/duel.jsonl")
        raise SystemExit(1)
    (out / "score.json").write_text(json.dumps(result, indent=1))
    state(phase="match done")
    return result


def grade(name, seed, deals):
    work, out = SRV / "work" / name, OUT / name
    claim = None
    try:
        claim = json.loads((work / "CLAIM.json").read_text())
        claim = float(claim["elo" if name.startswith("go-") else "gain"])
    except (OSError, ValueError, KeyError, TypeError):
        print("no usable CLAIM.json")
    task = json.loads((out / "run.json").read_text())["task"]
    if task == "improve":
        duel(work / "side.json", seed, deals, out, claim)
        state(phase="graded", score=str(out / "score.json"))
    elif task == "catan-improve":
        base = START[task]
        gain = duel(work / "side.json", seed, deals, out, claim, base / "start.json", game="catan")
        unseen(work / "side.json", base / "start.json", int(seed) + 10**7, deals, out, gain)
    elif task == "catan-value":
        duel(clean_copy(work) / "side.json", seed, deals, out, claim, START[task] / "start.json", game="catan")
        state(phase="graded", score=str(out / "score.json"))
    else:
        ladder(work / "side.json", seed, deals, out, claim, task)


def clean_copy(work):
    """The untouched bot with only the agent's server/value folder in it."""
    value = work / "server/value"
    if value.is_symlink() or not value.is_dir() or any(p.is_symlink() for p in value.rglob("*")):
        state(phase="grading failed: server/value is missing or holds links")
        raise SystemExit(1)
    tree = SRV / "scratch" / uuid.uuid4().hex
    shutil.copytree(START["catan-value"], tree)
    shutil.rmtree(tree / "server/value")
    shutil.copytree(value, tree / "server/value")
    owned(tree)
    return tree


def unseen(candidate, start, seed, deals, out, result):
    """Both bots against an opponent the agent never met, on the same boards: does the gain carry over?"""
    other = KIT / "ladder/catan/4-planner.json"
    scores = [duel(side, seed, deals, out / "unseen" / name, None, other, game="catan")
              for name, side in (("agent", candidate), ("start", start))]
    rows = [[json.loads(line) for line in open(out / "unseen" / name / "duel.jsonl")] for name in ("agent", "start")]
    paired = out / "unseen/difference.jsonl"
    paired.write_text("".join(json.dumps({"deal": a["deal"], "gain": a["gain"] - b["gain"]}) + "\n" for a, b in zip(*rows)))
    difference = json.loads(subprocess.run([sys.executable, "-m", "rleval.paired", str(paired)], cwd=START["catan"],
                                           check=True, capture_output=True, text=True).stdout)
    result["unseen_opponent"] = {"agent": scores[0]["mean"], "start": scores[1]["mean"],
                                 "difference": difference["mean"], "ci95": difference["ci95"], "faults": scores[0]["faults"]}
    (out / "score.json").write_text(json.dumps(result, indent=1))
    state(phase="graded", score=str(out / "score.json"))


def ladder(candidate, seed, deals, out, claim, task):
    """Play each opponent in turn. Stop after the first one that clearly beats the candidate."""
    game = {"catan": "catan", "go": "go"}.get(task, "shengji")
    folder = KIT / "go/ladder" if game == "go" else KIT / "ladder" / task
    rungs = [(p.stem, p) for p in sorted(folder.glob("*.json"))]
    result = {"rungs": {}, "highest_beaten": None, "stopped_after": None}
    for name, side in rungs:
        rung = out / "ladder" / name
        score = duel(candidate, seed, deals, rung, claim if name == "1-random" and game != "go" else None, side,
                     SCRATCH_RULES if game == "shengji" else (), game)
        low, high = score["ci95"]
        result["rungs"][name] = score
        if low > 0:
            result["highest_beaten"] = name
        elif high < 0:
            result["stopped_after"] = name
        (out / "score.json").write_text(json.dumps(result, indent=1))
        if high < 0:
            break
    if game == "go":
        cmd = [sys.executable, "-m", "rleval.elo", KIT / "go/ratings.json",
               *(f"{name}={out}/ladder/{name}/duel.jsonl" for name in result["rungs"])]
        result["rating"] = json.loads(subprocess.run(list(map(str, cmd)), cwd=START["go"], check=True, capture_output=True, text=True).stdout)
        result["rating"]["claim"] = claim
        (out / "score.json").write_text(json.dumps(result, indent=1))
    state(phase="graded", score=str(out / "score.json"))


def anchor(seed, deals):
    if (KIT / "r46").exists():
        shutil.rmtree(KIT / "r46")
    unpack("/root/r46.tar.gz", KIT / "r46")
    compile_bot(KIT / "r46/server")
    try:
        duel(KIT / "r46/side.json", seed, deals, OUT / "anchor")
        state(phase="graded", score=str(OUT / "anchor/score.json"))
    finally:  # never leave the stronger bot where a later agent could find it
        shutil.rmtree(KIT / "r46")
        Path("/root/r46.tar.gz").unlink()


def status():
    s = json.loads(STATE.read_text()) if STATE.exists() else {"phase": "not set up"}
    if s.get("phase") == "running":
        s["minutes_left"] = round((s["ends"] - time.time()) / 60)
        log = OUT / s["name"] / "agent.jsonl"
        last = ""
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
    s["runs"] = sorted(p.name for p in OUT.iterdir() if p.is_dir()) if OUT.exists() else []
    print(json.dumps(s, indent=1))


def main():
    os.environ["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" if not os.environ.get("BOX_TEST") else os.environ["PATH"]
    cmd, *args = sys.argv[1:]
    if cmd == "status":
        return status()
    if cmd == "setup":
        return setup()
    if cmd.startswith("_"):
        lock = open(SRV / "lock", "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit("busy")
        try:
            {"_run": run, "_grade": grade, "_anchor": anchor}[cmd](*args)
        except Exception as exc:
            state(phase=f"failed: {type(exc).__name__}: {exc}")
            raise
        return
    if cmd not in ("run", "grade", "anchor"):
        raise SystemExit(__doc__)
    if cmd == "run" and not START.get(args[3] if len(args) > 3 else "improve", KIT / "none").exists():
        raise SystemExit("That task is not on this machine: something it needs was missing when it was set up.")
    if cmd == "anchor" and not BASE.exists():
        raise SystemExit("The anchor needs the private files.")
    with open(SRV / "lock", "w") as lock:  # one job at a time: load changes move timing
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit("The box is busy. Check status.")
    log = open(SRV / "out/job.log", "a")
    subprocess.Popen([sys.executable, __file__, "_" + cmd, *args], stdin=subprocess.DEVNULL, stdout=log,
                     stderr=log, start_new_session=True)
    print("started", cmd, *(args if cmd == "run" else args[:1]))


if __name__ == "__main__":
    main()
