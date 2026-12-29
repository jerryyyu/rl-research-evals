# Games

Every game gets the same four layers. The launcher and grader know no game by name: they read
`game.json` in each folder here.

| Game | 1. Referee | 2. From scratch, against | 3. Improve | 4. Papers |
| --- | --- | --- | --- | --- |
| go | `go_match` | GNU Go and KataGo, rated in Elo | none: no corpus of our own | yes |
| go19 | `go19_match` | GNU Go, KataGo imitating human ranks and KataGo, rated in Elo | none: no corpus of our own | yes |
| chess | `chess_match` | Stockfish at rising strength, rated in Elo | none: no corpus of our own | yes |
| chess2 | `chess2_match` | Stockfish at rising strength, rated in Elo | none: no corpus of our own | yes |
| shengji | `duel` | our bots up to Release 45 | `improve`, starting from Release 45 | yes |
| catan | `catan_table` | our bots up to the planner with offers, then GoodSettler | `improve` and `value`, starting from that planner | yes |
| catan-rl | `catan_clock` | none: GoodSettler alone, never named to the agent | `improve`, starting from a self-play bot, its weights and its training code | yes |
| shengji-rl | `duel_clock` | none: Release 45 alone, never named to the agent | `improve`, starting from the strongest from-scratch bot | yes |
| chess2-rl | `chess2_match` | none: Stockfish at 100,000 positions a move alone, never named to the agent | `improve`, starting from the strongest from-scratch bot | yes |
| go19-rl | `go19_match` | none: KataGo's human-like network at 5 kyu alone, never named to the agent | `improve`, starting from the strongest from-scratch bot | yes |
| go19-plain | `go19_match` | as go19, but nothing may be learned from data | none | yes |
| catan-plain | `catan_table` | as catan, but nothing may be learned from data | none | yes |

1. **The game**: rules and a referee that plays paired matches between two bots.
2. **From scratch**: the agent gets the rules and a random player. Opponents run from weak to strong, and
   come from our own projects or from outside.
3. **Improve**: the agent starts from a strong bot. Only for games where we have one, with the experiments
   behind it.
4. **Research context**: any task can run with a library of research papers. Papers about the game itself are
   taken out. Compare runs with and without it to see whether a model can use research.

## Tasks without learning

`go19-plain` and `catan-plain` are the from-scratch tasks of `go19` and `catan` with one more rule: no neural networks, and nothing fitted to data.
Opponents, referees, limits and counts are the same, so the scores compare. Read each bot's files and log before you count its score.

## Tasks without opponents

`speed`, `catan-speed`, `shengji-speed`, `chess2-speed`, `go19-speed` and `loss` measure one submission instead of playing matches. Their `game.json` has `"measured": true`, and
each task in them borrows a game that is already here.

- **`speed/shengji`**: the agent makes a strong bot faster. The bot must choose the original's cards at every position that
  counts, or it scores 0. Positions are generated from the grading seed, and those where a tiny change in the networks'
  outputs changes the move do not count. The original and the new bot take turns on one core, and processor
  time on every core counts.
- **`catan-speed/improve`**: the same for the 4p Catan bot that `catan-rl` starts from, with its time limits removed so that it always does the
  same work. Every decision counts, trades included, except those too close to call.
- **`shengji-speed/improve`**: the same for the Sheng Ji bot that `shengji-rl` starts from, with a fixed number of playouts instead of a time
  limit. Every play counts: rounding changes too many plays to leave the close ones out, so the arithmetic must stay exactly the same.
- **`chess2-speed/improve`**: the same for the chess bot that `chess2-rl` starts from, searching 200,000 positions a move instead of keeping a
  clock. Every move counts, and the search repeats itself exactly. It has no reference of ours, so the result is the speed-up itself.
- **`go19-speed/improve`**: the same for the Go bot that `go19-rl` starts from, with 1,000 playouts a move instead of a clock. Every move counts. The
  playouts share one stream of random numbers, so the work must stay in the same order. It has no reference of ours either.
- **`loss/catan`**: the agent trains on a fixed set of games. Its model gets hidden positions in a sealed process, and a separate
  one that knows the winners scores its answers.

The scores with a reference run from 0, the starting files, to 1, a solution of our own that agents never see. They are not capped: a
better answer than ours scores above 1. The speed score is logarithmic, so doubling the speed is worth the same at any point.
`score.json` also has the raw numbers.

## Stronger opponents

When agents beat every opponent of a from-scratch task, add their bots as new ones:
`./add-opponent.py catan results/APP/out/RUN/bot.tar.gz 6-agent-a`. They go to `private/`. Scores from before and
after stay comparable for each opponent. Go and chess opponents need a measured rating, so this does not work there.

## Adding a game

1. Write a referee in `rleval/`, with the options and output of `chess_match.py`: `--baseline`, `--candidate`,
   `--seed0`, a count, `--workers`, `--out`; one JSON line per paired unit with `deal`, `gain`, `faults`,
   `over_target`, `decisions` and `seconds`. Start the candidate afresh for every game (`fresh=True`).
   If thinking longer should not count as an improvement, put the candidate on a clock (`rleval/move_clock.py`).
2. Make `games/NAME/` with `game.json`, `trees/scratch/` (what the agent starts with; `TASK.md` must say
   "You have 6 hours") and `ladder/` (one side file per opponent, weakest first).
3. Put anything that must stay private in `kit/private/games/NAME/`, in the same shape. Pack its `trees/` as
   `trees.tar.gz`.
4. Run `pytest tests/test_kit.py`, then a short run on the machine.

`game.json`:

| Key | Meaning |
| --- | --- |
| `referee`, `count` | The module in `rleval/`, and its option for the number of games |
| `files` | Other `rleval/` modules the referee needs. Agents get them too |
| `tree` | The trusted rules, if the referee takes `--referee` |
| `build`, `copy`, `setup` | Trees to compile, files to copy in, and a script to run, all during setup |
| `filter` | Patterns that name the game, to leave papers about it out of the library |
| `test` | The match every task of this game ends with: a `baseline` and a number of `games`. Leave it out if `ratings` already give every bot one number |
| `tasks` | `start` is the agent's folder. Graded by a `ladder` of opponents, or against one `baseline` |

With `"measured": true`, the referee runs in the box and writes one file, then runs again outside with `--summarize FILE` and prints
the score. Such a game has no `test`, `ladder` or `ratings`. It can have `check`, the count for the test during setup. Its tasks have `baseline`, passed on as it is,
`reference`, the result that scores 1, and `answers`, a file only the second step can read. In `args`, `@` marks a file in the game's folder.

A task can also have `equal_time` (a second match at the opponent's own speed; the referee must take `--pace`), `ratings` (known Elo per opponent), `claim` (the key read from `CLAIM.json`), `args` (more
referee options), `test_args` (options for the final `test`, which ignores `args`), `unseen` (a second opponent, to check that a gain carries over), `only` (the one folder
that is graded) and `anchor` (a stronger reference bot in `private/anchors/`).
