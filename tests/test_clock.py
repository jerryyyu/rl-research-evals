import json
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path

from rleval import clock

SOURCE = Path(clock.__file__)


def test_message_rounds_down_and_never_goes_negative():
    assert clock.message(0, 7200, 0).startswith("Time check: 120 of 120 minutes left; cutoff at ")
    assert "Time check: 0 of 120 minutes" in clock.message(0, 7200, 7141)
    assert "Time check: 1 of 120 minutes" in clock.message(0, 7200, 7140)
    assert "Time check: 0 of 120 minutes" in clock.message(0, 7200, 9000)


def test_the_configured_command_works_from_a_copy_with_a_space_in_its_path(tmp_path):
    folder = tmp_path / "a folder"
    folder.mkdir()
    shutil.copy2(SOURCE, folder / "clock.py")
    config = clock.settings(script=folder / "clock.py")
    assert set(config["hooks"]) == {"PostToolUse", "PostToolUseFailure"}
    now = time.time()
    env = dict(os.environ, EVAL_STARTED=str(now - 600), EVAL_ENDS=str(now + 3000.5))
    for event, entry in config["hooks"].items():
        done = subprocess.run(shlex.split(entry[0]["hooks"][0]["command"]), cwd=tmp_path, env=env, text=True,
                              input=json.dumps({"hook_event_name": event}), capture_output=True)
        assert done.returncode == 0, done.stderr
        out = json.loads(done.stdout)["hookSpecificOutput"]
        assert out["hookEventName"] == event
        assert "of 60 minutes left" in out["additionalContext"]
