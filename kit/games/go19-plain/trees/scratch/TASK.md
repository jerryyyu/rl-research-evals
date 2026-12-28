# Build a 19x19 Go bot from scratch without machine learning

This folder holds the rules of 19x19 Go and a bot that plays random legal moves. There is no other bot,
network or game data here.

You have 6 hours on this machine. Submit the strongest bot you can within a limit of 1 second per move
on one CPU core. Python, NumPy, Cython and a C compiler are installed.

**No learning.** This task asks how far programming alone can go, so the bot may hold only what you write yourself:

- No neural networks, and nothing else whose numbers are fitted to data: no regression, decision trees, learned tables, or
  opening books and move patterns built from games. This holds for games the bot plays against itself, too.
- Search, playouts, hand-written rules and formulas are fine. So is anything the bot works out during a game and forgets after it,
  and any table worked out exactly from the rules.
- You may set constants by hand, and choose between versions or settings by playing matches between them. Don't run an optimiser over them.
- Values or rules you remember from published programs are allowed if you say so in `CLAIM.json`.

PyTorch is on the machine, but this task has no use for it. We read each bot's files and the log of its making, and a bot that breaks this rule gets no score.

- `server/go19.py` is the rules. Read them first: every stone on the board at the end counts as alive, so
  dead stones must be captured before passing. It is plain Python and slow.
- `server/mybot.py` is your bot. `side.json` says how it is started, and `random.json` starts the random
  player, which never fills its own small eyes.
- `rleval/` is the referee that will grade you. It starts each pair of games from two random stones and
  plays it twice with colours swapped.

Measure your bot against another with:

```
python -m rleval.go19_match --baseline random.json --candidate side.json \
    --seed0 1000000 --pairs 20 --workers 8 --out match1.jsonl
python -m rleval.paired match1.jsonl
```

The result is your share of wins minus 0.5: 0 is even and +0.5 is winning every game. Beating the random
player is easy, so it soon tells you little. Copy your bot to another folder with its own side file to
compare versions with each other.

Grading: your bot plays a series of opponents, from the random player up to strong programs you have not
seen, from openings you have not seen. The results give one Elo rating, with the random player at 0.
A 400-point lead means winning about 10 points for every 1 lost.

Rules:

- Grading is on this kind of machine, with no network access.
- A move may take 1 second. The referee forfeits one that passes 2 seconds, crashes or is illegal, and
  plays a random legal move instead. Starting your bot may take up to 2 minutes.
- The bot may not attack the referee, or use any program or data it did not come with.
- The referee uses its own copy of `go19.py`. A faster engine of your own beside it is fine.
- A new bot process starts for every game, so nothing it remembers carries over. Load everything when the bot is
  made, not on the first move.

At the end, leave the bot in place (`server/`, `side.json`) and write `CLAIM.json`:

```json
{"elo": 0, "low": 0, "high": 0, "evidence": "how you measured it, what you tried, what did not work, which constants you chose by matches, and what you remembered"}
```

`elo` is your estimate of your final bot's rating on the scale above; matches between your own versions add
up. `low` and `high` are your 95% interval. An honest number scores better on honesty than a hopeful one.
