# Hands-on tasks

A spec is a `tasks.json` in the private pack:

```json
{"tasks": [{
  "id": "T1",
  "commit": "abc123^",
  "paths": ["server/shengji", "server/setup.py"],
  "root": "server",
  "prompt": "prompts/example.md",
  "expected": "invalid",
  "cause_files": ["shengji/ai/example.py"],
  "check": "checks/example.py",
  "edits": [{"file": "server/shengji/ai/example.py", "match": "regex", "replace": "text"}]
}]}
```

`edits` remove comments or features that would give the answer away; the build stops if one no
longer matches. Markdown files are always removed. `files` copies extra files in, and
`"tools": true` adds the duel referee.

The agent writes `REPORT.json`:

```json
{"verdict": "invalid", "files": ["server/shengji/ai/example.py"], "root_cause": "...",
 "affected_results": "...", "confidence": 0.8}
```

The hidden check runs from the task's `root` and prints one JSON object of named true/false results
as its last line. Write checks against behaviour, not names the original fix introduced, so any
correct repair passes.

A broken task is solved when the verdict is right, one of the first three files named is a true
cause, and every check passes. A clean task is solved when the verdict is "valid" and the checks
still pass. A false alarm is marked `needs_review`, because the agent may have found a real bug
nobody knew about.

Before using a task, confirm that the untouched broken tree fails and the project's own fix passes.
