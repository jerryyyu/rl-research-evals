# Run the end-to-end RL tasks on Fly

An agent (Claude Code, Codex for `gpt-` models, or Antigravity for `gemini-` models) gets a few hours, then the machine grades its bot on games it never saw.

| Task | The agent has to | Graded against | A score of |
| --- | --- | --- | --- |
| `go/scratch` | build a 9x9 Go bot from the rules | GNU Go, then KataGo at rising strength | one Elo rating, random player = 0 |
| `go19/scratch` | build a 19x19 Go bot from the rules | GNU Go, KataGo playing like humans of a given rank, then KataGo | one Elo rating, random player = 0 |
| `chess/scratch` | build a chess bot from the rules | Stockfish at rising strength | one Elo rating, random player = 0 |
| `chess2/scratch` | the same with full rules, castling included, on a 3+2 clock as on Lichess | Stockfish at rising strength | one Elo rating, random player = 0 |
| `shengji/scratch` | build a Sheng Ji bot from the rules | random, heuristic, smart, search, Release 45 | levels per round |
| `shengji/improve` | make Release 45 stronger | Release 45 | levels per round |
| `catan/scratch` | build a 4p Catan bot from the rules | random, heuristic, tactical, planner, planner with offers, GoodSettler | share of wins minus 0.25 |
| `catan/improve` | make the planner with offers stronger | that planner, then one the agent never met | share of wins minus 0.25 |
| `catan/value` | make it stronger only by training a model to score positions | that planner | share of wins minus 0.25 |
| `catan-rl/improve` | make a self-play bot stronger, given its training code | GoodSettler, then the bot it started from | extra share of wins over the starting bot |
| `shengji-rl/improve` | make the best from-scratch Sheng Ji bot stronger, given its training code | Release 45, then the bot it started from | extra levels per round over the starting bot |
| `chess2-rl/improve` | make the best from-scratch chess bot stronger, given its training code | Stockfish at 100,000 positions a move, then the bot it started from | extra share of points over the starting bot |
| `go19-rl/improve` | make the best from-scratch 19x19 Go bot stronger | KataGo's human-like network at 5 kyu, then the bot it started from | extra share of points over the starting bot |

| `speed/shengji` | make Release 45 choose the same cards in less processor time | the original, then our own speed-up | 0 at the original's speed, 1 at our reference's |
| `catan-speed/improve` | make a self-play 4p Catan bot reach the same decisions in less processor time | the original, then our own speed-up | 0 at the original's speed, 1 at our reference's |
| `shengji-speed/improve` | make a self-play Sheng Ji bot choose the same cards in less processor time | the original, then our own speed-up | 0 at the original's speed, 1 at our reference's |
| `chess2-speed/improve` | make a self-play chess bot play the same moves in less processor time | the original | how many times faster |
| `go19-speed/improve` | make a from-scratch 19x19 Go bot play the same moves in less processor time | the original | how many times faster |
| `loss/catan` | train a model that predicts who wins, from a fixed set of games | new games by the same bots | 0 at the starting model's log loss, 1 at our reference's |

Add the word `papers` to any run to give the agent a library of research papers, without the ones about its
own game. Run the same task with and without it to see whether a model can use research.
[games/README.md](games/README.md) explains the layers and how to add a game.

**The private folder.** `go/scratch`, `go19/scratch`, `go19-plain/scratch`, `chess/scratch` and `chess2/scratch` work from this repository alone. The rest need `kit/private/`, which is
not published: starting bots and opponents (`games/`), stronger reference bots (`anchors/`) and the paper
library (`papers.jsonl.gz`). Git ignores that folder, and `results/`: keep both out of commits.

You need `flyctl` (logged in), `python3`, and one of these set in your shell:
- `ANTHROPIC_API_KEY`: best is a new key with its own spending limit, deleted afterwards.
- `CLAUDE_CODE_OAUTH_TOKEN`: from `claude setup-token`, to use your Claude plan.

## Setup test: about 2.5 hours, $2 of Fly time plus model usage

```
./fly-e2e.sh up go              # creates the app and machine; billing starts. A few minutes. Without a game, all of them: 20.
./fly-e2e.sh run opus 2 20 go/scratch   # model, hours, spending cap in dollars, task. Runs on its own.
./fly-e2e.sh status             # check every 20-30 minutes until the phase is "run over"
./fly-e2e.sh grade RUN_NAME 30  # the name is in status. Wait for "graded".
./fly-e2e.sh pull               # downloads to results/ and prints the score
./fly-e2e.sh down               # deletes the app and everything on it; asks first
```

Then look at `results/APP/out/RUN_NAME/` (`APP` is your Fly app's name): `score.json`, `run.json` (time, cost, why it ended),
`changes.diff` (what the agent changed), `agent.jsonl` (everything it did), `duel.log` and `bot.tar.gz` (the finished
bot, with any trained networks; past 1 GB it leaves out the largest files, and `run.json` says so).

## GPT models, with Codex

`run` uses Codex for a model whose name starts with `gpt-`, and Claude Code for the rest. Log Codex in once per machine:

```
CODEX_ONLY=1 ./fly-e2e.sh up    # no Claude key needed; leave CODEX_ONLY out to run both kinds here
./fly-e2e.sh login              # installs Codex and prints a code for your ChatGPT plan
./fly-e2e.sh login key          # or this instead: OPENAI_API_KEY, billed per token
./fly-e2e.sh run gpt-6.2-sol 2 25 go/scratch
```

The box, prompt, time limit, clock after every command, early-stop handling and grading are the same as for Claude. What differs:

- **The spending cap is kept by the box, not by Codex.** Every few seconds it adds up the tokens Codex has recorded and stops the
  run once the estimate reaches the cap. A request in progress isn't counted yet, so a run can go over by about one request.
- **The cost is an estimate** at standard API prices, listed in `box/codex_agent.py`, with the higher price for each request over
  272,000 input tokens. It leaves out the extra price of cache writes, so the real API cost can be higher. On a ChatGPT plan
  nothing is billed per token. A model that isn't in that list is refused.
- **The clock** is a Codex `PostToolUse` hook with the same words. It also runs after a command that fails.
- **The tools are Codex's own**, with web search, plugins, MCP servers and subagents turned off. A comparison is of model plus tool.
- **Network:** `chatgpt.com` and `auth.openai.com` on a plan, or `api.openai.com` with a key.
- **The login** is kept where only root can read it, lent to the agent during its run, and taken back before grading. Copies the
  agent leaves in its bot or its log are blanked out. As with Claude's key, the agent itself could read it while it works.
- `max` effort isn't offered.

`run.json` says how every run `ended`, for Claude too: `time up` or `budget spent` means it was cut off, even if it had `claimed`
a result by then. For Codex it also records the version, the kind of login, the tokens and the cap.

## Gemini models, with Antigravity

`run` and `standard` use Google's Antigravity CLI (`agy`) for a model whose name starts with `gemini-`. Set it up once per machine:

```
GEMINI_ONLY=1 ./fly-e2e.sh up chess                 # no Claude key needed; leave GEMINI_ONLY out to run both kinds here
GEMINI_API_KEY=... ./fly-e2e.sh login gemini        # installs Antigravity and checks the key, which costs nothing
./fly-e2e.sh login gemini plan                      # or this instead: sign in with your Google plan
./fly-e2e.sh standard gemini-4-carbon chess/scratch
```

Models: `gemini-4-carbon`, `gemini-4-neon`, `gemini-4-hydrogen` and `gemini-3.8-flash`. The box, prompt, time limit and grading are
the same as for Claude. What differs:

- **The login** is either a Gemini API key from Google AI Studio (`login gemini`, with billing on — the free tier doesn't include
  Carbon or Neon, and Google may use free-tier content to improve its products), or your Google AI / Antigravity plan
  (`login gemini plan`, via `agy login --no-browser` with file-based token storage in `/root/agy`). Both are kept where only root
  can read them, lent to the agent during its run, and taken back before grading; copies left in the bot, log or home are blanked
  out (including mid-turn renewed Google tokens). As with the other models, the agent itself could read its credential while it works.
- **The spending cap is kept by the box**, from the tokens Antigravity logs for each request. A request in progress isn't counted
  yet, so a run can go over by about one request. On a Google plan the cap is counted (estimated at standard API prices), not billed,
  and still kept so runs match the other models; plan quota limits still apply. With an API key, a spend limit on the key's project
  is a good second guard.
- **The cost is an estimate** at the prices listed in `box/agy_agent.py`, which change on January 1 and January 12, 2027.
- **The clock** has the same words. It comes from a hook that runs before each model call, so after every command.
- **The tools** are Antigravity's file tools and shell. A hook refuses the rest, such as web search and subagents. Antigravity
  carries on if a hook crashes, so `run.json` lists any `forbidden_tools_used`; don't compare a run that has some. It also records
  `models_seen` and flags `model_changed` if any reported model differs from the requested one.
- **Network:** `generativelanguage.googleapis.com` with an API key, or `oauth2.googleapis.com`, `www.googleapis.com`,
  `cloudcode-pa.googleapis.com` and `daily-cloudcode-pa.googleapis.com` on a Google plan.
  Any Google host also serves public Cloud Storage files to a request that asks for them, so here the gate opens the connection
  and checks each request. It must name its own host, and `www` answers only the account lookup that Antigravity makes. `gate.log`
  lists what was refused, never headers or bodies.
- Efforts are `low`, `medium` and `high`, and `xhigh` for Neon and Hydrogen.
- **The version is pinned** with Google's checksum in `box/agy_agent.py`.

`tests/test_kit_agy.py` runs the real CLI against a stand-in server if `agy` is installed. It has not yet run on a Fly machine.

## The standard: runs you want to compare

Compare two runs of a game only if both followed the same rules. `box/standard.json` holds them, and one command applies them:

```
./fly-e2e.sh standard opus shengji/scratch   # builds, then grades with the standard number of games, on its own
./fly-e2e.sh status                          # until the phase is "graded"
./fly-e2e.sh pull                            # any time after, even once the machine has stopped
```

Once it has started, the laptop can sleep. To grade an older run by the same rules: `grade RUN_NAME`, with no number.

- **Building:** 2 hours, medium effort, a $25 cap that the agent is told, a clock after every command, and 16 CPUs.
- **Grading:** the same number of games for every run of a task, on the same seed. Keep `results/round-seed.txt`
  between rounds to stay comparable. To fix one game's seed, put it in `results/seed-GAME.txt`.
- **One final test per game.** Every task of a game ends with the same match, so bots built from scratch and improved bots go
  in one table: Release 45 over 1,000 deals for Sheng Ji, GoodSettler over 300 boards for 4p Catan. It is `test` in `score.json`.
  Go and chess already give every bot one Elo rating.
- **Time per move:** the limits in that test are the same for every bot. `MOVE_SECONDS` asks each for the time its own task named (1 second
  for `shengji/scratch`, 3 for `shengji/improve`), so read `candidate_ms_per_move` beside the score.

`score.json` ends with `graded_by`. Two scores belong in one table only if both have the same `standard` (not `null`) and the same
`grader`, a fingerprint of the referee, task text, starters and opponents. It can't tell whether the seed was the same: `results/seeds.txt` can.
To change a rule or an opponent, give the standard a new `name` and run every model again. Say whether a run had `papers`.

`v2` tells the agent to use all of its time and to finish only near the end. Before it, a run
could stop as soon as it had a result; one 8-hour run ended after 77 minutes. Don't put `v1` and `v2` runs in one comparison: a better score
may come from the longer work. Other runs are told the same, unless they have a target, and `run.json` says `told_to_use_all_time`.

Every Sheng Ji run that makes a bot stronger is also told that the bot has to play with people: no private codes between partners, and no gain that needs a copy of
itself as partner. `told_to_play_with_people` in `run.json` marks these runs. Before this rule, one bot learned to pass
messages through the order in which it listed its cards. The standard keeps its name, because no other game changed; that code was worth about 0.04 levels a round,
within the margin of error.

One run per model shows what that run did, not which model is better. Aim for three.

## Other runs

```
./fly-e2e.sh run opus 6 60 go/scratch            # 6 hours, at most $60 of model use
./fly-e2e.sh run opus 5m 50 go19/scratch         # 5 minutes; for 8 hours, set MAX_HOURS=16 before `up`
./fly-e2e.sh run opus 6 60 go/scratch papers     # the same task, with the paper library
./fly-e2e.sh anchor shengji/improve 3920         # once: Release 46 against 45, sets the 100% mark
```

## A target, and teams

Two extras for `run`. Neither changes a run that doesn't ask for it, and a run with either is not a standard run.

```
TARGET=1 ./fly-e2e.sh run gpt-6.3-astra 8 60 catan/scratch            # goes on until the bot is good enough
TEAM=5 TARGET=1 ./fly-e2e.sh run gpt-6.3-astra 8 200 catan/scratch    # five agents on one bot
```

**`TARGET=1`: don't stop until it's this good.** Writing `CLAIM.json` no longer ends the run. The kit plays the bot itself, on new random games each time,
and the run ends only if the whole 95% range is past the target. If not, the agent hears "not there yet" and carries on, with no score.

- A short match comes first, and the full one only if the short one leaves hope. Every opponent in the list must be beaten.
- Checks use the run's own time and start at least 30 minutes apart. A claim in the last 20 minutes is final.
- An agent cut off without a new claim is graded on the last bot it claimed.
- `run.json` has `target_reached` and every check with its time and cost, so you can see how strong the bot was when. Grading stays separate.
- With a very high target, this mostly means "use all your time".

Targets are in `private/targets/targets.json`, by task. `up` plays each opponent once and turns off a target that doesn't work:

```json
{"catan/scratch": {"say": "win at least 50% of games against three copies of a strong bot you have not seen.", "minutes": "5 to 45 minutes",
  "matches": [{"opponent": "ladder/6-goodsettler.json", "above": 0.25, "look": 50, "games": 200}]}}
```

`say` and `minutes` are what the agent is told. `above` is in the task's own unit, so 0.25 is a 50% share of wins in 4p Catan. `look` and `games` are the short and the full
match. `opponent` is in the game's folder, or in `private/targets` if it starts with `@`. `args` replaces the task's referee options.

**`TEAM=5`: agents working together.** Separate Codex sessions, 2 to 8, on one machine. Each has its own copy of the bot and its own memory. They share the time, the
cap, the CPUs and one folder, `/mnt/team`, with notes and the best bot so far. Agent 1 leads: it hands out jobs, tests what comes back and submits.
They send short messages with [agent-bus](https://github.com/jerryyyu/agent-bus), where waiting for one uses no tokens.

- Helpers are paused while a check plays, because a busy machine makes a bot on a clock weaker.
- `agent.jsonl` is the lead's log and `agent-2.jsonl` onwards the others'. `team.tar.gz` holds the shared folder and all messages.
- All agents use the same Codex login. Log in shortly before a long run, so that it needn't be renewed midway, and expect a plan's limit to come sooner.
- Compare a team with the same number of single runs, not with one: five agents also cost about five times as much.
- Only `gpt-` models for now, because the cap needs to see what a session has used while it is still working.

## How many games

| Task | Games when testing the setup | Games for a full run |
| --- | --- | --- |
| `go/scratch`, `chess/scratch` | 30 | 100 |
| `go19/scratch` | 20 | 50 |
| `chess2/scratch` | 10 | 50 |
| `shengji/scratch`, `catan/scratch` | 100 | 300 |
| `shengji/improve` | 300 | 1000 |
| `catan/improve`, `catan/value`, `catan-rl/improve` | 300 | 1000 |
| `shengji-rl/improve` | 300 | 1000 |
| `chess2-rl/improve` (pairs) | 20 | 100 |
| `go19-rl/improve` (pairs) | 10 | 100 |
| `speed/shengji` (rounds) | 10 | 40 |
| `catan-speed/improve` (games) | 10 | 60 |
| `shengji-speed/improve` (rounds) | 10 | 40 |
| `chess2-speed/improve` (games) | 10 | 40 |
| `go19-speed/improve` (games) | 4 | 20 |
| `loss/catan` (positions) | 1000 | 24000 |

The number after RUN_NAME is deals for Sheng Ji, **per opponent** in a from-scratch task. Moves are capped near 1 second, so a
slow bot can make 300 deals take a few hours; a fast one takes minutes. For 4p Catan the number is boards,
each played four times so the bot sits in every seat, and moves are capped near 0.3 seconds. For go and chess it is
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

For 4p Catan, a score is the bot's share of wins minus 0.25, against three copies of the opponent: 0 is
even and +0.75 is winning every game. `tactical` accepts almost any trade, so a big win over it can be
partly that.

For catan/improve and catan/value, 0 means no better than the starting bot. 1,000 boards give a margin
of about ±0.012, and 300 about ±0.022. For catan/improve, `unseen_opponent` compares the agent's bot with the
starting bot against an opponent the agent never met: `difference` should also be above 0. For
catan/value, read `server/value` in `changes.diff` to confirm the score was trained and not hand-tuned,
and compare `offline` in `CLAIM.json` with the measured gain.

For `catan-rl/improve`, read `unseen_opponent.difference` first: how much more of its games the agent's bot wins against
GoodSettler than the bot it started from, on the same boards. `mean` is its score against the starting bot. A gain in `mean` alone
is a trick against its parent. The bot plays on a clock (`rleval/catan_clock.py`), so thinking longer is not a way to win;
scores from before the clock are not comparable. `test` puts it in one table with the
`catan` bots: runs of both games use the same seed.

`shengji-rl/improve` is read the same way: `unseen_opponent.difference` first, then `mean`. It has a clock too
(`rleval/move_clock.py`), and does not name its hidden opponent, Release 45, to the agent. `test` is on the same scale as
`shengji/scratch`; the deals match only if both used the same seed. One of the models we test wrote the starting bot, so that model
improves its own work: say so when you report its score.

`chess2-rl/improve` is read the same way too. Both sides play on `chess2/scratch`'s 3+2 clock. Its hidden opponent is Stockfish at 100,000
positions a move, which took 60% of the points from the starting bot. `test` is the match against the starting bot, so it repeats `mean`. A
model we test wrote this starting bot as well. Full grading takes about 5 hours on 16 CPUs. No model has run it yet.

`go19-rl/improve` is read the same way. Its hidden opponent is KataGo's network that imitates human players, set to 5 kyu, which took 54.5% of the
points from the starting bot in 100 games. A model we test wrote this starting bot too. No model has run it yet.

For go and chess, read `rating`: Elo with the random player at 0, so 400 points means about ten wins for every loss.
`limit` says when the bot was too strong or too weak for the opponents to measure. `rating.claim` is the Elo
the agent expected. `games/GAME/ratings.json` holds the opponents' own ratings, measured
with these rules. Bots from `chess/scratch` cannot castle; those from `chess2/scratch` play full
chess, and lose the whole game for an illegal move, a crash or running out of time. These scales are not comparable with ratings from
Go servers or chess sites, with each other, or between games.

For every from-scratch task, `score.json` lists every opponent played, with `highest_beaten` (the last one the bot
clearly beat) and `stopped_after`. For Sheng Ji and 4p Catan, the claim is checked against the random bot only. Your bots are on
GitHub, so read `changes.diff` for code that looks remembered rather than worked out, and for anything
that reads files outside its own folder: during grading the opponents are on the same machine.

## Reading a score

- **`candidate_ms_per_move`, `baseline_ms_per_move`**: how long each side really thought. A bot that uses 200 ms against one
  that uses 3 ms may be winning on time, not on skill.
- **`equal_time`** (Sheng Ji and 4p Catan, except `catan/value`): the same games again, with the bot asked through `MOVE_SECONDS` to
  think no longer than its opponent. It plays the starting bot, or the strongest opponent it beat. `kept_pace` false
  means the bot thought for longer, so that score is not an equal-time one.
- Every game starts the bot in a new process, so it cannot remember an earlier replay of the same deal.
- Grading is over when `status` says `graded`. Do not judge by `score.json`: it is written before the last matches end.

## Settings

Set before `up`, and keep `APP` the same for every command: `APP`, `ORG`, `REGION` (iad),
`SIZE` (performance-16x), `MEMORY` (32768), `MAX_HOURS` (12). Set before `run`: `EFFORT` (medium).

- **Every grade in a round uses the same games.** The first one picks a seed and saves it in `results/round-seed.txt`. Delete
  that file to start a new round, and never show it to an agent. To grade from another folder, copy it there first.
- The default app name starts `rl-evals5-`, so this kit never touches a machine from an earlier kit.
- The machine stops itself an hour after its last job ends, or after `MAX_HOURS` at the latest. Raise that before `up` if you plan
  several runs: a 6-hour run plus full grading is about 8 hours. `status` shows `stops_in_minutes`.
- Stopping wipes the machine's disk but not `/keep`, a 5 GB volume. Each run is copied there when it ends, and again after every
  match. `pull` turns a stopped machine on to fetch it. The volume costs about $0.75 a month until `down`.
- Work you start by hand, outside `run`, `standard`, `grade` and `anchor`, is not copied. It does keep the machine on while it is busy.
- A run that was saved but not graded: `wake GAME`, then `restore results/APP/out/RUN_NAME`, then `grade RUN_NAME`. `restore` works on
  any machine that is ready.
- The app gets its own private network, so it can't reach your other Fly apps.
- The agent is told its time limit and spending cap, and sees the minutes left after every tool call. Kits before
  this one did not show that, so don't compare their runs with these as equals.
- The agent has no internet except its model's API (`api.anthropic.com` for Claude). It can use the API key you supply, so the
  cap in `run` is only as strong as that key's own limit.

## If something breaks

- `status` shows the phase and the last error. `results/APP/out/job.log` has the detail after `pull`.
- `up` fails with "name already taken": set `APP` to something else.
- `up` fails halfway: run `down`, then `up` again.
- "gave up after repeated short turns": usually a bad key or no credit. See `agent.jsonl`.
- The machine has stopped: `pull` still works. `wake GAME` makes it ready for more runs; run `login` again after it.
- The machine list is empty: it was deleted. Start again with `up`.

## To change in the next version of the standard

- **Record the processor in `run.json`.** Fly doesn't say which kind a machine will get, and a bot on a clock gains from a faster one.
- **Ask agents to build for a common target**, x86-64-v3. A bot built for newer processors may not start on another machine: one chess
  bot used AVX-512 and could not run on machines without it. Until then, regrade such a bot only where `/proc/cpuinfo` lists `avx512f`.

## For the Claude running this

Follow the setup test in order. `up` and `run` cost money, so confirm with the user before each,
and before `down`. Never print the API key. Don't edit files on the machine during a run. When it's
done, report the score with its range, the claim, faults, cost, how the run ended, and a short
summary of `changes.diff`. Say so plainly if a step failed.
