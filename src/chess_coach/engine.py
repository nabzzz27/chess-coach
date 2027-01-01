"""Stockfish as a long-running process that is restarted if it dies."""

import os
import shutil
from dataclasses import dataclass

import chess
import chess.engine

from chess_coach.game import Game

# Apps started outside a terminal may not have Homebrew on their PATH.
FALLBACK_PATHS = ("/opt/homebrew/bin/stockfish", "/usr/local/bin/stockfish")


class EngineError(Exception):
    """Stockfish gave no answer."""


@dataclass
class Line:
    score: str
    moves: list[chess.Move]


class Engine:
    def __init__(self) -> None:
        self._process: chess.engine.SimpleEngine | None = None

    def _start(self) -> chess.engine.SimpleEngine:
        path = os.environ.get("STOCKFISH_PATH") or shutil.which("stockfish")
        path = path or next((p for p in FALLBACK_PATHS if os.path.exists(p)), None)
        if not path:
            raise EngineError("Stockfish is not installed. Run: brew install stockfish")
        process = chess.engine.SimpleEngine.popen_uci(path)
        options: dict[str, int | bool] = {
            "Threads": max(1, min(4, (os.cpu_count() or 2) // 2)),
            "Hash": 128,
        }
        if elo := os.environ.get("CHESS_ELO"):
            options |= {"UCI_LimitStrength": True, "UCI_Elo": int(elo)}
        try:
            process.configure(options)
        except Exception:
            process.close()
            raise
        return process

    def analyse(self, board: chess.Board) -> list[Line]:
        """Up to three lines for the side to move, best first."""
        for last_try in (False, True):
            try:
                self._process = self._process or self._start()
                limit = chess.engine.Limit(time=float(os.environ.get("CHESS_THINK_SECONDS", "1")))
                with self._process.analysis(board, limit, multipv=3) as analysis:
                    best = analysis.wait().move
                    lines = [
                        Line(describe(info["score"]), info["pv"])
                        for info in analysis.multipv
                        if info.get("pv")
                    ]
                if best is None:
                    raise EngineError("Stockfish returned no move.")
                # A strength limit changes only the final choice, not the lines.
                if best not in [line.moves[0] for line in lines]:
                    lines.insert(0, Line("chosen for the strength limit", [best]))
                return sorted(lines, key=lambda line: line.moves[0] != best)[:3]
            except (chess.engine.EngineError, TimeoutError, OSError, ValueError) as error:
                self.close()
                if last_try:
                    raise EngineError(
                        f"Stockfish failed: {error or type(error).__name__}"
                    ) from error
        raise AssertionError("unreachable")

    def suggest(self, game: Game) -> list[tuple[chess.Move, str]]:
        """The best moves, remembered in the game so one position keeps one answer."""
        if game.current_suggestion() is None or not game.candidates:
            game.candidates = [(line.moves[0], line.score) for line in self.analyse(game.board)]
            game.suggestion = (game.board.fen(), game.candidates[0][0])
        return game.candidates

    def close(self) -> None:
        if self._process:
            self._process.close()
            self._process = None


def describe(score: chess.engine.PovScore) -> str:
    if mate := score.white().mate():
        return f"{'White' if mate > 0 else 'Black'} mates in {abs(mate)}"
    pawns = (score.white().score() or 0) / 100
    if abs(pawns) < 0.3:
        return "about equal"
    return f"{'White' if pawns > 0 else 'Black'} is ahead by {abs(pawns):.1f} pawns"
