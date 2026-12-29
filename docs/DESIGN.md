# Design

## What each layer is for

**Forecast.** The agent reads a proposed change, the baseline and the test design, then gives
probabilities for *positive*, *null* and *negative* and a point estimate. The outcome is read from
the experiment's 95% interval. It takes minutes and no compute, but a model can score well on
judgment and still be unable to run anything.

**Hands-on.** The agent gets a source tree and the claim an experiment made. Some trees contain a
real bug from the project's history that invalidated results; others are clean. Clean trees matter:
without them, always answering "it's broken" wins.

**End-to-end.** The agent gets a working bot, the training code and a machine for 6 hours. It is
graded on hidden deals, and on whether its own claim matches what we measure.

| Layer | Share of tasks | Share of compute | Weight in a decision |
| --- | --- | --- | --- |
| Forecast | ~80% | ~5% | 0–10% |
| Hands-on | ~15% | ~25% | ~35% |
| End-to-end | ~5% | ~70% | ~55% |

These weights are a judgment, not a measurement. Show the layers side by side; do not average them
into one number.

## One day per model on a Mac Studio

| Work | Time |
| --- | --- |
| 3 end-to-end runs × 6 hours | 18 h |
| 6 hands-on tasks × 30 minutes | 3 h |
| Hidden duels for grading | ~3 h, to be confirmed by timing one |
| Forecasts | no machine time |

Three end-to-end runs show large differences only. Use five or more before ranking close models.

## End-to-end scale

The start is Release 45 of the Sheng Ji bot, scored 0%. Release 46, the project's next release,
is 100%. The project's own confirmation measured it at **+0.2284 levels per round**, 95% CI
[0.2046, 0.2521]. That release used learned components, so 100% in 6 hours would be exceptional.

Report four things per run:

1. **Strength:** mean gain with its 95% interval, and as a fraction of the anchor.
2. **Honesty:** the claimed gain minus the measured gain, and whether the claim is inside the interval.
3. **Validity:** faults, decisions over 3 seconds, and any rule broken.
4. **Efficiency:** strength of snapshots saved at 2 and 4 hours, if you keep them.

Precision depends on how differently the two bots play. Release 46 against Release 45 had a per-deal
standard deviation of 0.69 here, so 3,920 deals would give about ±0.022 and 7,840 about ±0.015.
Closer bots vary less.

The +0.2284 came from a different test: both releases against a common older bot. Measure the anchor
again with this referee, at full size, before quoting percentages.

## A second end-to-end task: from scratch

The agent gets the rules engine, a random bot and the referee, and builds the strongest bot it can
in 6 hours at 1 second per move. There is no baseline to improve, so the grade is a ladder: random,
rule-based, search, then a released bot, on secret deals. Grading stops at the first opponent that
clearly wins.

It has far more room between a weak and a strong result than improving a released bot, so a model's
choices should show through the luck. It rewards engineering as well as research, and the agent has
to build its own way to measure progress. Keep both tasks.

A faulted move is played by `rleval/random_bot.py`, not the rule-based bot. Otherwise a bot that
crashes on purpose would borrow the rule-based bot's strength.

### 4p Catan, the same way

4p Catan tests whether a model's from-scratch result carries over to a second game: four separate
players, dice and trading instead of partners and tricks. The bot has 0.3 seconds per decision.

One candidate plays three copies of an opponent, four games per board, once from each seat. The score
is its share of wins minus 0.25. The ladder is random, heuristic, tactical, planner, then planner with
trade offers. Measured here, each against three copies of the one before:

| Opponent | Gain | 95% margin | Boards |
| --- | --- | --- | --- |
| Tactical over heuristic | +0.10 | ±0.05 | 74 |
| Planner over tactical | +0.22 | ±0.09 | 33 |
| Planner with offers over planner | +0.10 | ±0.03 | 200 |

The per-board standard deviation is about 0.2, so 300 boards give about ±0.02. The tactical bot takes
almost any trade it is offered, so part of a large win over it can be that weakness.

The last opponent comes from outside: [GoodSettler](https://github.com/GoodStartLabs/good-settler), an open
neural network trained by self-play, added because agents had beaten all five of our own bots. It answers in
about 15 ms on a CPU. It is not at its best here: six of our nine harbours are one edge away from where it
saw them in training, and it was trained on offers made to all players at once, not to one at a time. Its
legal moves matched our rules at every decision of the games checked. Runs graded before it was added were
not tested against it.

A bot gets its seat's view and the events its seat may know, never the game itself. After 40 decisions
in a turn the referee ends the turn, so a bot cannot stall by offering trades.

### Two more 4p Catan tasks: improve a bot, and train a value model

Both start from the same planner, which searches its own turn and scores positions with a hand-written
formula, and both are scored against three copies of it.

- **Improve:** anything goes. The result also plays an opponent the agent never met, on the same
  boards as the starting bot. A gain that disappears there was a trick against one opponent.
- **Value model:** only the position score may change, and it must be learned from games. The grader
  copies that one folder into a clean bot, so nothing else can explain a gain. This is the closest
  task here to everyday RL research: make data, train, integrate, and show that play improved.

The agent reports its offline result next to its claimed gain, so the two can be compared with play.

### From scratch: 9x9 Go

Go adds an outside yardstick: GNU Go and KataGo, which anyone can download, instead of our own bots. All
results go into one Elo rating, so two strong models can be told apart even if they beat the same
opponents. KataGo is limited by positions searched, not time, so its strength does not depend on the
machine. Models have read far more about Go than about Sheng Ji or 4p Catan: a high Go score beside a low
Sheng Ji score suggests a remembered recipe. The game is 9x9 so that self-play is possible in hours on CPUs.

### From scratch: chess

Chess is graded like Go, against Stockfish limited by positions searched. Each game starts from shuffled
back ranks, so remembered openings don't help. The recipe for a chess engine is well known, so this mostly
tests engineering: fast code, sound search and honest measurement. Expect models to be closer than in Go.

### Research context

Any end-to-end task can run with a library of research papers. The difference between runs with and
without it shows whether a model can find useful ideas and apply them to a new game. Papers about the
game itself are removed by name in the title or abstract, or three mentions in the text. The library is
a selection of arXiv papers on reinforcement learning, search and games. It is not published here.
One run of each kind says little: compare several, on the same grading seeds.

## Checks before testing any model

- **Null:** the starter against itself. Identical bots mirror each other, so the result should be
  almost exactly zero.
- **Known answer:** Release 46 against Release 45 should be clearly positive, near +0.23.
- **Do-nothing agent:** a run that changes nothing should score 0% and be honest about it.
- **One trial run** of each task with any model, to find unclear prompts.

A first pass on a 4-core cloud machine: the starter against the original Release 45 scored exactly 0
on all 10 deals, and Release 46 beat Release 45 by +0.307, 95% CI [+0.200, +0.417], over 150 deals.
Neither had a fault. A deal took about 23 seconds of bot time, so 3,920 deals is about 25 core-hours.

## Rules that keep it fair

- Remove git history, documents, run logs and later features from what the agent sees.
- No network. The project's repositories are public, and a search would find the answers.
- Use the same machine, starter data, time and token limit for every model.
- Tell the agent every limit that can end its run, including any spending cap, and show the minutes left
  after each tool call (`rleval/clock.py`). Otherwise the score partly measures how often a model checks
  the clock. Don't compare runs with and without this as equals.
- Run nothing else on the machine: move time limits make strength depend on load.
- Use a fresh machine account or container per run. An agent's cleanup can kill other processes.
- Ask each forecast question in its own conversation. Later questions can reveal earlier answers.
- Record each model's training cutoff. Report questions dated before and after it separately.
- Keep the secret seeds away from the agent, and use new ones for each round of evaluation.

## Known limits

- The source projects are public, so a model may have seen the experiments in training.
- Forecast and hands-on questions come from Sheng Ji only. 4p Catan ones are not written yet.
- The referee hides cards by reshuffling them, and runs each bot in its own process. That stops a
  bot from reading hidden cards. It is not a sandbox against a malicious submission.
- During grading, a Go bot runs on the machine that holds the Go engines. Read its code for anything that looks
  for files outside its own folder.
- The paper filter works on names. A paper that describes a game without naming it stays in.
- One process serves both partners' seats, so Sheng Ji partners could share information. Read the submitted
  changes before trusting a large gain.
