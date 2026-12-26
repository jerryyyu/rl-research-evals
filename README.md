# RL research evals

Can an LLM agent do useful reinforcement-learning research? These evals use the experiment history
of two game-AI projects, [Sheng Ji](https://github.com/jerryyyu/shengji) and
[Catan](https://github.com/jerryyyu/catan-ai).

| Layer | What the agent does | Status |
| --- | --- | --- |
| Forecast | Predicts whether a past experiment helped, did nothing or hurt | Scorer here; 40 questions, private |
| Hands-on | Decides in 30 minutes whether an experiment's code is sound, and fixes it if not | Builder and grader here; 6 tasks, private |
| End-to-end | Has 6 hours to make a bot stronger, and says by how much | Builder, referee and statistics here; starter bot, private |
| From scratch | Has 6 hours to build a Sheng Ji or Catan bot from the rules alone, and says how good it is | Referees and random bots here; starters and opponents, private |
| Catan: improve a bot, or train a value model | Has 6 hours to make a planner win more, by any means or only with a learned position score | Referee here; starters, private |
| From scratch: 9x9 Go | Has 6 hours to build a Go bot from the rules alone. Rated in Elo against GNU Go and KataGo | All here |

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

# From scratch, Go: engines are downloaded; a rating from several matches
bash kit/go/get_engines.sh
python -m rleval.go_match --baseline kit/go/ladder/4-gnugo.json --candidate side.json \
    --seed0 SECRET --pairs 100 --workers 8 --out runs/gnugo.jsonl
python -m rleval.elo kit/go/ratings.json 4-gnugo=runs/gnugo.jsonl

# From scratch, Catan: one bot against three copies of an opponent, from every seat
python -m rleval.catan_table --referee CATAN/server --baseline opponent.json \
    --candidate side.json --seed0 SECRET --boards 300 --workers 8 --out runs/catan.jsonl
python -m rleval.paired runs/catan.jsonl
```

The referee tests need game code: set `SHENGJI_SERVER` to a built Sheng Ji `server` folder and
`CATAN_SERVER` to a folder holding `catan_ai`. Without them, those tests are skipped.

For timed runs, `rleval/clock.py` shows a Claude Code agent the minutes it has left after every tool call:

```
export EVAL_STARTED=$(date +%s); export EVAL_ENDS=$((EVAL_STARTED + 7200))
claude -p "$TASK" --settings "$(python rleval/clock.py settings)"
```

`examples/forecast/` has made-up questions showing the format.

Agent-written code runs during grading. Use a disposable container or a dedicated machine, with no
network access and nothing else of value on it.
