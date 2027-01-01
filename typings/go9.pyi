"""Types for the rules in go9.py and go19.py, which stay as plain as the agents get them."""

SIZE: int
POINTS: int
PASS: int
EMPTY: int
BLACK: int
WHITE: int
NEIGHBOURS: list[list[int]]

class Game:
    board: list[int]
    to_play: int
    moves: list[int]
    def copy(self) -> Game: ...
    @property
    def over(self) -> bool: ...
    def is_legal(self, move: int) -> bool: ...
    def play(self, move: int) -> None: ...
    def score(self) -> float: ...
