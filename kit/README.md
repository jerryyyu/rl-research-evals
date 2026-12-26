# Run the end-to-end RL tasks on Fly

A Claude agent gets a few hours, then the machine grades its bot on games it never saw. One task works from
this repository alone:

- **go**: build a 9x9 Go bot from the rules and a random player. Its opponents are the random player, GNU Go
  (also with some of its moves made random) and KataGo at rising strength. The score is one Elo rating.

The other five need the private folder described below:

- **improve** (the default): make the Release 45 bot stronger. Graded against the original.
- **scratch**: build a bot from the rules and a random player. Graded up a ladder: random, heuristic,
  smart, basic search, Release 45. It stops at the first opponent that clearly beats the bot.
- **catan**: the same idea for four-player Catan. Ladder: random, heuristic, tactical, planner, planner
  with trade offers. The strongest Catan bots are not included: their networks are not in the repo.
- **catan-improve**: make the planner-with-offers bot stronger, by any means.
- **catan-value**: make the same bot stronger only by training a model to score positions. The grader
  copies `server/value/` into a clean bot, so changes anywhere else have no effect.

**The private folder.** Put `base.tar.gz` (starting bots), `ladder/` (opponents) and `r46.tar.gz` (the stronger
reference bot) in `kit/private/`. Git ignores that folder, and `results/`: keep both out of commits.
Without it, only the go task runs.

You need `flyctl` (logged in), `python3`, and one of these set in your shell:
- `ANTHROPIC_API_KEY`: best is a new key with its own spending limit, deleted afterwards.
- `CLAUDE_CODE_OAUTH_TOKEN`: from `claude setup-token`, to use your Claude plan.

## Setup test: about 2.5 hours, $2 of Fly time plus model usage

```
./fly-e2e.sh up                 # creates the app and machine; billing starts. A few minutes.
./fly-e2e.sh run opus 2 20      # model, hours, spending cap in dollars. Runs on its own.
./fly-e2e.sh status             # check every 20-30 minutes until the phase is "run over"
./fly-e2e.sh grade RUN_NAME 300 # the name is in status. Wait for "graded".
./fly-e2e.sh pull               # downloads to results/ and prints the score
./fly-e2e.sh down               # deletes the app and everything on it; asks first
```

Then look at `results/out/RUN_NAME/`: `score.json`, `run.json` (time, cost, why it ended),
`changes.diff` (what the agent changed), `agent.jsonl` (everything it did) and `duel.log`.

## Full runs

```
./fly-e2e.sh anchor 3920        # once: Release 46 against 45, sets the 100% mark
./fly-e2e.sh run opus 6 60      # then grade RUN_NAME 3920
```

From scratch:

```
./fly-e2e.sh run opus 2 20 go        # setup test; then grade RUN_NAME 30
./fly-e2e.sh run opus 6 60 go        # full run; then grade RUN_NAME 100
./fly-e2e.sh run opus 2 20 scratch   # setup test; then grade RUN_NAME 100
./fly-e2e.sh run opus 6 60 scratch   # full run; then grade RUN_NAME 300
./fly-e2e.sh run opus 2 20 catan     # setup test; then grade RUN_NAME 100
./fly-e2e.sh run opus 6 60 catan     # full run; then grade RUN_NAME 300
./fly-e2e.sh run opus 2 20 catan-value     # setup test; then grade RUN_NAME 300. Same for catan-improve
./fly-e2e.sh run opus 6 60 catan-value     # full run; then grade RUN_NAME 1000
```

For scratch, the number after RUN_NAME is deals **per opponent**. Moves are capped near 1 second, so a
slow bot can make 300 deals take a few hours; a fast one takes minutes. For Catan the number is boards,
each played four times so the bot sits in every seat, and moves are capped near 0.3 seconds. For go it is
pairs of games per opponent, and moves are capped near 1 second.

Run one job at a time. The box refuses a second, because load changes how strong the bots play.
Runs can follow each other on the same machine: an agent cannot see the kit, the opponents or earlier
runs. Use the same `SIZE` for every model.

Percent of Release 46 = the run's `mean` divided by the anchor's `mean`.

## Reading a score

`mean` is levels per round gained over the starting bot, with a 95% range in `ci95`. At 300 deals
the margin can be about ±0.08, so only a large change shows. `claim` is what the agent said it
gained. Check that `faults` and `candidate_over_time` are near zero, and read `changes.diff` before
believing a large gain.

For Catan, a score is the bot's share of wins minus 0.25, against three copies of the opponent: 0 is
even and +0.75 is winning every game. `tactical` accepts almost any trade, so a big win over it can be
partly that.

For catan-improve and catan-value, 0 means no better than the starting bot. 1,000 boards give a margin
of about ±0.012, and 300 about ±0.022. For catan-improve, `unseen_opponent` compares the agent's bot with the
starting bot against an opponent the agent never met: `difference` should also be above 0. For
catan-value, read `server/value` in `changes.diff` to confirm the score was trained and not hand-tuned,
and compare `offline` in `CLAIM.json` with the measured gain.

For go, read `rating`: Elo with the random player at 0, so 400 points means about ten wins for every loss.
`limit` says when the bot was too strong or too weak for the opponents to measure. `rating.claim` is the Elo
the agent expected. `go/ratings.json` holds the opponents' own ratings, measured on 9x9 with these rules.
They are not comparable with ratings from Go servers.

For scratch, catan and go, `score.json` lists every opponent played, with `highest_beaten` (the last one the bot
clearly beat) and `stopped_after`. For scratch and catan, the claim is checked against the random bot only. Your bots are on
GitHub, so read `changes.diff` for code that looks remembered rather than worked out, and for anything
that reads files outside its own folder: during grading the opponents are on the same machine.

## Settings

Set before `up`, and keep `APP` the same for every command: `APP`, `ORG`, `REGION` (iad),
`SIZE` (performance-16x), `MEMORY` (32768), `MAX_HOURS` (12).

- The default app name starts `rl-evals5-`, so this kit never touches a machine from an earlier kit.
- The machine stops itself after `MAX_HOURS`. **Anything not pulled is lost**, so raise it before
  `up` if you plan several runs: a 6-hour run plus full grading is about 8 hours.
- The app gets its own private network, so it can't reach your other Fly apps.
- The agent is told its time limit and spending cap, and sees the minutes left after every tool call. Kits before
  this one did not show that, so don't compare their runs with these as equals.
- The agent has no internet except `api.anthropic.com`. It can use the API key you supply, so the
  cap in `run` is only as strong as that key's own limit.

## If something breaks

- `status` shows the phase and the last error. `results/out/job.log` has the detail after `pull`.
- `up` fails with "name already taken": set `APP` to something else.
- `up` fails halfway: run `down`, then `up` again.
- "gave up after repeated short turns": usually a bad key or no credit. See `agent.jsonl`.
- The machine list is empty: it hit `MAX_HOURS` or was deleted. Start again with `up`.

## For the Claude running this

Follow the setup test in order. `up` and `run` cost money, so confirm with the user before each,
and before `down`. Never print the API key. Don't edit files on the machine during a run. When it's
done, report the score with its range, the claim, faults, cost, how the run ended, and a short
summary of `changes.diff`. Say so plainly if a step failed.
