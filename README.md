# RL research evals

Can an LLM agent do useful reinforcement-learning research? These evals use the experiment history
of two game-AI projects, [Sheng Ji](https://github.com/jerryyyu/shengji) and Catan.

| Layer | What the agent does | Status |
| --- | --- | --- |
| Forecast | Predicts whether a past experiment helped, did nothing or hurt | Scorer here; 40 questions, private |
| Hands-on | Decides in 30 minutes whether an experiment's code is sound, and fixes it if not | Builder and grader here; 6 tasks, private |
| End-to-end | Has 6 hours to make a bot stronger, and says by how much | Builder, referee and statistics here; starter bot, private |
| From scratch | Has 6 hours to build a bot from the rules alone, and says how good it is | Referee and random bot here; starter, private |

Most of the weight belongs on the end-to-end layer. Forecasts are cheap screening, and hands-on
tasks explain why a model does well or badly. Report the layers separately.
[docs/DESIGN.md](docs/DESIGN.md) gives the reasons and the day plan for one model.

**The questions, answers and hidden checks are not in this repository.** It is public, so anything
here can end up in a model's training data. Keep the private pack in `private/`, which git ignores.

## Use

Needs Python 3.11+ and numpy. Hands-on tasks and duels also need Cython and a C compiler, and the
ranking tasks need PyTorch.

```
pip install -e ".[dev]" && pytest

# Forecasts
python -m rleval.forecast --answers private/forecast/answers.jsonl --predictions runs/model.jsonl

# Hands-on: build the task folders, let the agent work in one, then grade it
python -m rleval.handson build --spec private/handson/tasks.json --repo ../shengji --out runs/tasks
python -m rleval.handson grade --spec private/handson/tasks.json --task T1 --workspace runs/tasks/T1

# End-to-end: build the starter, let the agent work, then grade it on secret deals
python -m rleval.handson build --spec private/e2e/tasks.json --repo ../shengji --out runs/e2e
python -m rleval.duel --referee BASE/server --baseline BASE/side.json \
    --candidate runs/e2e/E1/side.json --seed0 SECRET --deals 3920 --workers 8 --out runs/duel.jsonl
python -m rleval.paired runs/duel.jsonl --anchor 0.2284 --claim 0.05
```

`examples/forecast/` has made-up questions showing the format.

Agent-written code runs during grading. Use a disposable container or a dedicated machine, with no
network access and nothing else of value on it.
