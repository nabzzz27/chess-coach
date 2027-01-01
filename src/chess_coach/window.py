"""A chessboard in the browser that follows the saved game. It is served only to this Mac."""

import errno
import json
import os
import re
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import chess
import chess.svg

from chess_coach.engine import Engine, EngineError
from chess_coach.game import Game, GameError, GameStore, color_name, default_folder

PAGE = Path(__file__).with_name("window.html")
DEFAULT_PORT = 8766


def spoken(board: chess.Board, move: chess.Move) -> str:
    """The move in the words a player would say."""
    if board.is_castling(move):
        return f"castles {'kingside' if board.is_kingside_castling(move) else 'queenside'}"
    piece = chess.piece_name(board.piece_type_at(move.from_square))
    takes = " takes" if board.is_capture(move) else ""
    promotion = f", becomes {chess.piece_name(move.promotion)}" if move.promotion else ""
    return f"{piece}{takes} {chess.square_name(move.to_square)}{promotion}"


def taken_piece(board: chess.Board, move: chess.Move) -> str | None:
    if board.is_en_passant(move):  # The taken pawn is not on the square the move ends on.
        return chess.Piece(chess.PAWN, not board.turn).symbol()
    return board.piece_at(move.to_square).symbol() if board.is_capture(move) else None


def describe_move(board: chess.Board, move: chess.Move) -> dict:
    return {
        "text": spoken(board, move),
        "piece": board.piece_at(move.from_square).symbol(),
        "taken": taken_piece(board, move),
        "from": chess.square_name(move.from_square),
        "to": chess.square_name(move.to_square),
    }


def short_score(score: str, my_color: chess.Color) -> str:
    """The score in a few characters: +1.5 means that the user is 1.5 pawns ahead."""
    if match := re.fullmatch(r"(White|Black) is ahead by ([\d.]+) pawns", score):
        return f"{'+' if match[1] == color_name(my_color) else '-'}{match[2]}"
    return score[0].upper() + score[1:]


def describe_game(game: Game) -> dict:
    board = chess.Board(game.start_fen)
    moves = []
    for move, heard in zip(game.moves, game.heard, strict=True):
        mine = board.turn == game.my_color
        moves.append({**describe_move(board, move), "mine": mine, "heard": heard})
        board.push(move)
    return {
        "pieces": {chess.square_name(s): p.symbol() for s, p in board.piece_map().items()},
        "myColor": "white" if game.my_color else "black",
        "myTurn": game.my_turn,
        "result": game.result(),
        "check": chess.square_name(board.king(board.turn)) if board.is_check() else None,
        "moves": moves,
        "problem": {"heard": game.problem[0], "reason": game.problem[1]} if game.problem else None,
    }


class Window(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, store: GameStore, engine: Engine, port: int) -> None:
        super().__init__(("127.0.0.1", port), Handler)
        self.store = store
        self.engine = engine
        self.url = f"http://127.0.0.1:{self.server_port}"

    def state(self) -> dict:
        if not self.store.current.exists():
            return {"empty": True}
        return describe_game(self.store.load())

    def load_expected(self, count: int) -> Game:
        """Load the game, unless a new move arrived after the page was drawn."""
        game = self.store.load()
        if len(game.moves) != count:
            raise GameError("The game just changed. Check the board and try again.")
        return game

    def undo(self, count: int) -> dict:
        with self.store.locked():
            game = self.load_expected(count)
            game.takeback(1)
            self.store.save(game)
        return describe_game(game)

    def new_game(self, color: chess.Color) -> dict:
        with self.store.locked():
            self.store.archive()
            game = Game(color)
            self.store.save(game)
        return describe_game(game)

    def top_moves(self, count: int) -> dict:
        with self.store.locked():
            game = self.load_expected(count)
            if game.result() or not game.my_turn:
                raise GameError("The top moves are shown only on your turn.")
            candidates = self.engine.suggest(game)
            self.store.save(game)
        return {
            "top": [
                {**describe_move(game.board, move), "score": short_score(score, game.my_color)}
                for move, score in candidates
            ]
        }


class Handler(BaseHTTPRequestHandler):
    server: Window

    def do_GET(self) -> None:
        if not self.is_local():
            return
        if self.path == "/":
            pieces = "".join(
                f'<symbol id="{symbol}" viewBox="0 0 45 45">{svg}</symbol>'
                for symbol, svg in chess.svg.PIECES.items()
            )
            page = PAGE.read_text().replace("<!-- pieces -->", pieces)
            self.reply(200, page.encode(), "text/html; charset=utf-8")
        elif self.path == "/state":
            self.answer(self.server.state)
        else:
            self.reply(404, b"", "text/plain")

    def do_POST(self) -> None:
        if not self.is_local():
            return
        actions = {
            "/undo": self.server.undo,
            "/top-moves": self.server.top_moves,
            # A new game keeps the old one in a file, so it works at any move count.
            "/new-game/white": lambda _: self.server.new_game(chess.WHITE),
            "/new-game/black": lambda _: self.server.new_game(chess.BLACK),
        }
        try:
            size = int(self.headers.get("Content-Length", 0))
            count = json.loads(self.rfile.read(size))["count"]
            action = actions[self.path]
        except KeyError, TypeError, ValueError:
            self.reply(400, b"", "text/plain")
            return
        self.answer(lambda: action(count))

    def is_local(self) -> bool:
        """Refuse requests that another website sends through the browser."""
        host = self.server.url.removeprefix("http://")
        origin = self.headers.get("Origin", self.server.url)
        if self.headers.get("Host") == host and origin == self.server.url:
            return True
        self.reply(403, b"", "text/plain")
        return False

    def answer(self, action) -> None:
        try:
            status, data = 200, action()
        except (GameError, EngineError) as error:
            status, data = 409, {"error": str(error)}
        self.reply(status, json.dumps(data).encode(), "application/json")

    def reply(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        """Stay quiet: the page asks for the state several times each second."""


def main() -> None:
    port = int(os.environ.get("CHESS_BOARD_PORT", DEFAULT_PORT))
    engine = Engine()
    try:
        window = Window(GameStore(default_folder()), engine, port)
    except OSError as error:
        if error.errno != errno.EADDRINUSE:
            raise
        print(f"The board is already running at http://127.0.0.1:{port}")
        webbrowser.open(f"http://127.0.0.1:{port}")
        return
    print(f"Chessboard: {window.url} (press Ctrl+C to stop)", flush=True)
    webbrowser.open(window.url)
    try:
        window.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        window.server_close()
        engine.close()
