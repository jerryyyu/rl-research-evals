# Time-limited Codex runs

This example covers the agent step between building a task and grading it.
It targets `@openai/codex@0.180.0` and Python 3.10+. Check `codex exec --help`
and `codex exec resume --help` when upgrading.

**Only use this inside an external sandbox.** The command disables the CLI's
approval prompts and sandbox. Supply your own trusted `boxed` runner that
isolates an unprivileged agent on a fresh disposable machine, hides the grader,
opponents, secrets and earlier runs, restricts network access to the model
service, and kills the entire process tree on exit or timeout. Never run the
command directly on your workstation. Treat any agent-readable credential
as exposed to candidate code. Use isolated credentials and a clean environment.

```python
from codex_runner import run

result = run(
    boxed, work, clean_env, log_path, model, 2,
    initial=task_prompt,
    followup=lambda seconds: continuation_prompt(seconds),
    effort="medium",
)
```

The caller supplies the task's original prompts and a fresh, private log path.
The runner receives `(argv, work, env, stream, seconds, gate=True)`, writes
JSON events to the stream and returns an exit code or `"time up"`. Keep session
state for resumption within one run. Use separate state for each candidate.
Run grading separately with networking off after the agent exits.

The time limit does not cap spending. Usage sums completed turns only. A
partial final turn can be missing. Cached input is already included in input.
Keep raw events private. Report the model, effort, CLI version, time limit
and uncertainty alongside scores.
