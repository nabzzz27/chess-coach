"""The real state of one chess game: reading moves, undoing them and saving."""

import fcntl
import json
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import chess

PIECES = {
    "king": "K",
    "queen": "Q",
    "rook": "R",
    "bishop": "B",
    "knight": "N",
    "horse": "N",
    "pawn": "",
}
# File letters that speech recognition often confuses.
SOUND_ALIKE_FILES = "bcdeg"

COORDINATES = re.compile(r"([a-h][1-8])-?([a-h][1-8])=?([qrbnQRBN])?")
NOTATION = re.compile(r"([KQRBN])?([a-h])?([1-8])?(x)?([a-h][1-8])(?:=?([QRBNqrbn]))?")


class GameError(Exception):
    """A request that does not fit the game. The game is unchanged."""


def color_name(color: chess.Color) -> str:
    return "White" if color else "Black"


def normalize(text: str) -> str:
    """Turn typed or spoken move text into compact notation, such as Nxf6."""
    text = text.strip().rstrip(".!?+# ")
    lower = text.lower()
    if re.fullmatch(r"[o0]-?[o0]-?[o0]", lower):
        return "O-O-O"
    if re.fullmatch(r"[o0]-?[o0]", lower):
        return "O-O"
    if "castle" in lower:
        if re.search(r"queen|long", lower):
            return "O-O-O"
        if re.search(r"king|short", lower):
            return "O-O"
        raise GameError("Castle kingside or queenside?")
    text = re.sub(r"\b(check ?mate|check|mate|en passant|e\.p)\b", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(takes|captures|capture|take)\b", "x", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b(promotes to|promotes|promote to|to|on|the)\b", " ", text, flags=re.IGNORECASE
    )
    for word, letter in PIECES.items():
        text = re.sub(rf"\b{word}\b", letter, text, flags=re.IGNORECASE)
    text = re.sub(r"[\s.+#]", "", text)
    # Speech can arrive with capital squares or files: F3, ExD5.
    text = re.sub(r"[A-H](?=[1-8])|^[ACDEFG](?=x)", lambda m: m[0].lower(), text)
    return text


def read_move(board: chess.Board, text: str) -> chess.Move:
    """Find the one legal move that the text describes, or say why there is none."""
    clean = normalize(text)
    if clean in ("O-O", "O-O-O"):
        kingside = clean == "O-O"
        for move in board.legal_moves:
            if board.is_castling(move) and board.is_kingside_castling(move) == kingside:
                return move
        raise GameError(f"{color_name(board.turn)} cannot castle {clean} now.")

    if match := COORDINATES.fullmatch(clean):
        origin, target = (chess.parse_square(name) for name in match.groups()[:2])
        piece = board.piece_at(origin)
        if piece is None or piece.color != board.turn:
            raise GameError(
                f"{color_name(board.turn)} has no piece on {chess.square_name(origin)}."
            )
        found = [m for m in board.legal_moves if m.from_square == origin and m.to_square == target]
        return choose(board, text, found, piece.piece_type, target, match[3])

    # In lowercase text, "b" is the b-file, but the other piece letters are unambiguous.
    if clean[:1] in ("n", "k", "q", "r"):
        clean = clean[0].upper() + clean[1:]
    match = NOTATION.fullmatch(clean)
    if not match:
        raise GameError(f"Could not read '{text}' as a move.")
    letter, from_file, from_rank, takes, target_name, promotion = match.groups()
    piece_type = chess.PIECE_SYMBOLS.index(letter.lower()) if letter else chess.PAWN
    target = chess.parse_square(target_name)
    found = [
        m
        for m in board.legal_moves
        if m.to_square == target
        and board.piece_type_at(m.from_square) == piece_type
        and (not from_file or chess.square_file(m.from_square) == "abcdefgh".index(from_file))
        and (not from_rank or chess.square_rank(m.from_square) == int(from_rank) - 1)
    ]
    # A pawn can take en passant, where the target square is empty.
    if takes and not board.piece_at(target) and not any(board.is_capture(m) for m in found):
        raise GameError(f"There is nothing to take on {target_name}.")
    if piece_type == chess.PAWN and not from_file and not takes:
        # "d5" means a pawn push. A pawn capture must say that it takes.
        found = [m for m in found if not board.is_capture(m)]
    if not found and clean[0] == "b" and from_file:
        try:
            return read_move(board, "B" + clean[1:])
        except GameError:
            pass
    return choose(board, text, found, piece_type, target, promotion)


def choose(
    board: chess.Board,
    text: str,
    found: list[chess.Move],
    piece_type: chess.PieceType,
    target: chess.Square,
    promotion: str | None,
) -> chess.Move:
    if not found:
        reason = why_illegal(board, piece_type, target)
        close = similar_moves(board, piece_type, target)
        hint = f" Did you mean {' or '.join(close)}?" if close else ""
        raise GameError(f"{text} is not legal: {reason}.{hint}")
    if any(m.promotion for m in found):
        if not promotion:
            raise GameError(f"{text} promotes. To which piece?")
        found = [
            m for m in found if m.promotion and chess.piece_symbol(m.promotion) == promotion.lower()
        ]
    elif promotion:
        raise GameError(f"{text} is not a promotion.")
    if len(found) > 1:
        raise GameError(f"{text} is ambiguous: {' or '.join(board.san(m) for m in found)}?")
    return found[0]


def why_illegal(board: chess.Board, piece_type: chess.PieceType, target: chess.Square) -> str:
    side, piece, square = (
        color_name(board.turn),
        chess.piece_name(piece_type),
        chess.square_name(target),
    )
    origins = board.pieces(piece_type, board.turn)
    if not origins:
        return f"{side} has no {piece}"
    if board.color_at(target) == board.turn:
        return f"{side}'s own {chess.piece_name(board.piece_type_at(target))} is on {square}"
    if any(m.to_square == target and m.from_square in origins for m in board.pseudo_legal_moves):
        return f"{side} is in check" if board.is_check() else f"it leaves {side}'s king in check"
    if piece_type == chess.PAWN:
        if board.piece_at(target):
            return f"{square} is occupied, so a pawn cannot step there"
    elif any(reaches(piece_type, o, target) for o in origins):
        return f"the {piece}'s path to {square} is blocked"
    return f"no {side} {piece} can reach {square}"


def reaches(piece_type: chess.PieceType, origin: chess.Square, target: chess.Square) -> bool:
    """Whether the piece could make this move on an empty board."""
    empty = chess.Board(None)
    empty.set_piece_at(origin, chess.Piece(piece_type, chess.WHITE))
    return target in empty.attacks(origin)


def similar_moves(
    board: chess.Board, piece_type: chess.PieceType, target: chess.Square
) -> list[str]:
    """Legal moves that could have been misheard as this one, closest first."""

    def distance(move: chess.Move) -> int | None:
        same_piece = board.piece_type_at(move.from_square) == piece_type
        file, heard_file = chess.square_file(move.to_square), chess.square_file(target)
        rank, heard_rank = chess.square_rank(move.to_square), chess.square_rank(target)
        if move.to_square == target:
            # The square was heard well, so the piece name was probably dropped.
            return 0
        if rank == heard_rank:
            letters = {"abcdefgh"[file], "abcdefgh"[heard_file]}
            if letters <= set(SOUND_ALIKE_FILES) or abs(file - heard_file) == 1:
                return 1 if same_piece else 3
        if file == heard_file and abs(rank - heard_rank) == 1 and same_piece:
            return 2
        return None

    ranked: dict[str, int] = {}
    for move in board.legal_moves:
        if (score := distance(move)) is not None:
            ranked[board.san(move)] = score
    return sorted(ranked, key=ranked.__getitem__)[:3]


@dataclass
class Game:
    my_color: chess.Color
    start_fen: str = chess.STARTING_FEN
    moves: list[chess.Move] = field(default_factory=list)
    # A suggestion counts only for the exact position it was made in.
    suggestion: tuple[str, chess.Move] | None = None
    # The best moves for the suggestion's position, best first, each with its score in words.
    candidates: list[tuple[chess.Move, str]] = field(default_factory=list)
    # The user's words for each move, shown in the window so a misheard move is easy to see.
    heard: list[str] = field(default_factory=list)
    # The last rejected request: the user's words and the reason.
    problem: tuple[str, str] | None = None

    def __post_init__(self) -> None:
        try:
            self.board = chess.Board(self.start_fen)
        except ValueError as error:
            raise GameError(f"Invalid position: {error}") from error
        if not self.board.is_valid():
            raise GameError("Invalid position: this cannot occur in a chess game.")
        for move in self.moves:
            if move not in self.board.legal_moves:
                raise GameError(f"Saved game is damaged at {move.uci()}.")
            self.board.push(move)
        # Games saved before the words were recorded have none.
        self.heard += [""] * (len(self.moves) - len(self.heard))

    @property
    def my_turn(self) -> bool:
        return self.board.turn == self.my_color

    def side(self, color: chess.Color) -> str:
        return f"{color_name(color)} ({'you' if color == self.my_color else 'opponent'})"

    def result(self) -> str | None:
        outcome = self.board.outcome()
        if outcome is None:
            return None
        ending = outcome.termination.name.replace("_", " ").capitalize()
        if outcome.winner is None:
            return f"{ending}. Draw."
        return f"{ending}. You {'win' if outcome.winner == self.my_color else 'lose'}."

    def play(self, text: str, mine: bool, heard: str = "") -> str:
        if result := self.result():
            raise GameError(f"The game is over: {result}")
        if mine != self.my_turn:
            last = f" Last move: {self.last_move()}." if self.moves else ""
            raise GameError(f"It is {self.side(self.board.turn)} to move.{last} Was a move missed?")
        if text.strip().lower() == "suggested":
            move = self.current_suggestion()
            if move is None:
                raise GameError("There is no suggestion for this position. Which move was played?")
        else:
            move = read_move(self.board, text)
        san = self.board.san(move)
        self.board.push(move)
        self.moves.append(move)
        self.heard.append(heard)
        self.problem = None
        return san

    def current_suggestion(self) -> chess.Move | None:
        if self.suggestion and self.suggestion[0] == self.board.fen():
            return self.suggestion[1]
        return None

    def takeback(self, count: int) -> None:
        if count > len(self.moves):
            raise GameError(f"Only {len(self.moves)} moves have been played.")
        for _ in range(count):
            self.moves.pop()
            self.heard.pop()
            self.board.pop()
        self.problem = None

    def correct(self, number: int, color: chess.Color, text: str, heard: str = "") -> str:
        """Replace one earlier move and keep the later ones, or change nothing."""
        old = chess.Board(self.start_fen)
        index = None
        for i, move in enumerate(self.moves):
            if old.fullmove_number == number and old.turn == color:
                index = i
                break
            old.push(move)
        if index is None:
            raise GameError(f"{color_name(color)} has no move {number} in this game.")
        new = old.copy()
        replacement = read_move(new, text)
        san = new.san(replacement)
        old.push(self.moves[index])
        new.push(replacement)
        for move in self.moves[index + 1 :]:
            # The same squares with a different piece would be a different move.
            same_piece = old.piece_at(move.from_square) == new.piece_at(move.from_square)
            if not same_piece or move not in new.legal_moves:
                raise GameError(
                    f"{san} does not fit the later move {numbered(old, move)}. Nothing was "
                    "changed. Take back to the wrong move and enter the moves again."
                )
            old.push(move)
            new.push(move)
        self.moves[index] = replacement
        self.heard[index] = heard
        self.problem = None
        self.board = new
        return san

    def last_move(self) -> str:
        before = self.board.copy()
        return numbered(before, before.pop())

    def move_list(self) -> str:
        return chess.Board(self.start_fen).variation_san(self.moves) if self.moves else "none"


def numbered(board: chess.Board, move: chess.Move) -> str:
    dots = "." if board.turn else "..."
    return f"{board.fullmove_number}{dots} {board.san(move)}"


def default_folder() -> Path:
    """Where the live game is saved. The tools and the window must use the same place."""
    folder = os.environ.get("CHESS_GAMES_DIR")
    return Path(folder) if folder else Path(__file__).resolve().parents[2] / "games"


class GameStore:
    """Keeps the current game in a file, so it outlives the server and the conversation."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.current = folder / "current.json"

    @contextmanager
    def locked(self) -> Iterator[None]:
        """Keep other threads and programs from changing the game during a change."""
        self.folder.mkdir(parents=True, exist_ok=True)
        with (self.folder / ".lock").open("w") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            yield

    def load(self) -> Game:
        try:
            data = json.loads(self.current.read_text())
            saved = data["suggestion"]
            return Game(
                my_color=data["my_color"] == "white",
                start_fen=data["start_fen"],
                moves=[chess.Move.from_uci(m) for m in data["moves"]],
                suggestion=(saved[0], chess.Move.from_uci(saved[1])) if saved else None,
                candidates=[
                    (chess.Move.from_uci(move), score) for move, score in data.get("candidates", [])
                ],
                heard=data.get("heard", []),
                problem=tuple(data["problem"]) if data.get("problem") else None,
            )
        except FileNotFoundError:
            raise GameError("No game yet. Start one with new_game.") from None
        except (ValueError, KeyError, TypeError) as error:
            raise GameError(f"The saved game in {self.current} cannot be read.") from error

    def save(self, game: Game) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        data = {
            "my_color": color_name(game.my_color).lower(),
            "start_fen": game.start_fen,
            "moves": [m.uci() for m in game.moves],
            "suggestion": [game.suggestion[0], game.suggestion[1].uci()]
            if game.suggestion
            else None,
            "candidates": [(move.uci(), score) for move, score in game.candidates],
            "heard": game.heard,
            "problem": game.problem,
        }
        # Write, then rename, so a crash cannot leave half a game.
        temporary = self.current.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=2))
        os.replace(temporary, self.current)

    def archive(self) -> None:
        if self.current.exists():
            stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S-%f")
            self.current.rename(self.folder / f"{stamp}.json")
