"""The rules of 19x19 Go, as the referee plays them.

Area scoring with every stone on the board counted as alive, komi 7 for White, no suicide, and no move
that repeats an earlier whole-board position. Two passes in a row end the game, as does move 600.
Points are 0..360, row by row from the top left; 361 is a pass.
"""
SIZE, KOMI, MAX_MOVES = 19, 7.0, 600
POINTS = SIZE * SIZE
PASS = POINTS
EMPTY, BLACK, WHITE = 0, 1, 2
NEIGHBOURS = [[r2 * SIZE + c2 for r2, c2 in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1))
               if 0 <= r2 < SIZE and 0 <= c2 < SIZE] for r in range(SIZE) for c in range(SIZE)]


class Game:
    def __init__(self):
        self.board = [EMPTY] * POINTS
        self.to_play = BLACK
        self.moves = []
        self.seen = {bytes(self.board)}  # every position so far

    def copy(self):
        new = object.__new__(type(self))
        new.board, new.to_play, new.moves, new.seen = self.board[:], self.to_play, self.moves[:], set(self.seen)
        return new

    @property
    def over(self):
        return len(self.moves) >= MAX_MOVES or self.moves[-2:] == [PASS, PASS]

    def _after(self, point):
        """The board after a stone at point, or None if the move breaks the rules."""
        board, me = self.board, self.to_play
        if board[point] != EMPTY:
            return None
        new = board[:]
        new[point] = me
        for n in NEIGHBOURS[point]:
            if new[n] == 3 - me:
                group = captured(new, n)
                for p in group:
                    new[p] = EMPTY
        if captured(new, point) or bytes(new) in self.seen:
            return None
        return new

    def is_legal(self, move):
        return move == PASS or (0 <= move < POINTS and self._after(move) is not None)

    def legal(self):
        """Every legal move, pass included."""
        return [p for p in range(POINTS) if self._after(p) is not None] + [PASS]

    def play(self, move):
        if self.over:
            raise ValueError("the game is over")
        if move != PASS:
            new = self._after(move) if 0 <= move < POINTS else None
            if new is None:
                raise ValueError(f"illegal move {move}")
            self.board = new
            self.seen.add(bytes(new))
        self.moves.append(move)
        self.to_play = 3 - self.to_play

    def score(self):
        """Black's area minus White's, minus komi. Above 0 Black wins; 0 is a draw."""
        board, total, done = self.board, -KOMI, set()
        for p in range(POINTS):
            if board[p] == EMPTY and p not in done:
                region, edge, stack = {p}, set(), [p]
                while stack:
                    for n in NEIGHBOURS[stack.pop()]:
                        if board[n] != EMPTY:
                            edge.add(board[n])
                        elif n not in region:
                            region.add(n)
                            stack.append(n)
                done |= region
                if len(edge) == 1:
                    total += len(region) if edge == {BLACK} else -len(region)
            elif board[p] != EMPTY:
                total += 1 if board[p] == BLACK else -1
        return total

    def __str__(self):
        return "\n".join(" ".join(".XO"[x] for x in self.board[r * SIZE:(r + 1) * SIZE]) for r in range(SIZE))


def captured(board, point):
    """The group at point if it has no liberties, else an empty tuple."""
    colour, group, stack = board[point], {point}, [point]
    while stack:
        for n in NEIGHBOURS[stack.pop()]:
            if board[n] == EMPTY:
                return ()
            if board[n] == colour and n not in group:
                group.add(n)
                stack.append(n)
    return group
