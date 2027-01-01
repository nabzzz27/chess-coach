"""MCP tools that let Claude follow a chess game and answer with Stockfish's moves."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Literal

import chess
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from chess_coach.engine import Engine, EngineError
from chess_coach.game import Game, GameError, GameStore, default_folder

INSTRUCTIONS = """\
Tracks one live chess game and gets moves from Stockfish.
The tools hold the real board. Never work out a position or choose a move yourself,
even if the tools fail and the user asks for any move.
Record every move that was really played, one play call per move, in the order played.
If a tool returns an error, the board did not change unless the error says so.
Pass on its question in a few words, and never pick a replacement move yourself.
"""

mcp = MCPServer("chess", instructions=INSTRUCTIONS)
store = GameStore(default_folder())
engine = Engine()

MoveText = Annotated[
    str,
    Field(
        description="Standard notation (Nf6, exd5, O-O, e8=Q) or squares (g8f6). "
        "Write what was said. Do not change it to make it legal. "
        "In play, 'suggested' means that the user played the last suggestion."
    ),
]


Heard = Annotated[
    str,
    Field(description="The user's own words for this move, exactly as received"),
]


@contextmanager
def one_at_a_time() -> Iterator[None]:
    """Run one tool call at a time, and show its expected errors to Claude."""
    with store.locked():
        try:
            yield
        except (GameError, EngineError) as error:
            raise ToolError(str(error)) from error


def suggest(game: Game) -> str:
    """Ask Stockfish for a move and remember it, without playing it."""
    move, _ = engine.suggest(game)[0]
    store.save(game)
    return game.board.san(move)


def answer(game: Game, done: str) -> str:
    """Confirm a change that is already saved, then add what comes next."""
    if result := game.result():
        return f"{done}. {result}"
    if not game.my_turn:
        return f"{done}."
    try:
        return f"{done}. Play {suggest(game)}."
    except EngineError as error:
        raise EngineError(
            f"{done} was recorded, but there is no suggestion. {error}. "
            "Try best_move. Do not suggest a move yourself."
        ) from error


@mcp.tool()
def new_game(
    my_color: Annotated[Literal["white", "black"], Field(description="The user's color")],
    fen: Annotated[
        str | None, Field(description="Starting position, only if not the normal one")
    ] = None,
) -> str:
    """Start a new game. The previous game is kept in a file."""
    with one_at_a_time():
        game = Game(my_color == "white", fen or chess.STARTING_FEN)
        store.archive()
        store.save(game)
        return answer(game, "Okay")


@mcp.tool()
def play(
    move: MoveText,
    by: Annotated[Literal["me", "opponent"], Field(description="'me' is the user")],
    heard: Heard = "",
) -> str:
    """Record one move that was really played on the board.

    After an opponent's move, the reply repeats that move and gives the best answer.
    A suggestion is not a played move: record it only when the user says they played it.
    """
    with one_at_a_time():
        game = store.load()
        try:
            san = game.play(move, by == "me", heard)
        except GameError as error:
            game.problem = (heard or move, str(error))
            store.save(game)
            raise
        store.save(game)
        return answer(game, "Okay" if by == "me" else san)


@mcp.tool()
def best_move() -> str:
    """Get Stockfish's best move for the side to move. This does not play it."""
    with one_at_a_time():
        game = store.load()
        if result := game.result():
            raise GameError(f"The game is over: {result}")
        if game.my_turn:
            return suggest(game)
        move = engine.analyse(game.board)[0].moves[0]
        return f"It is the opponent's turn. Their best move is {game.board.san(move)}."


@mcp.tool()
def takeback(
    count: Annotated[
        int, Field(ge=1, description="Single moves to remove, counting both sides")
    ] = 1,
) -> str:
    """Remove the last moves, for a takeback or a misheard move."""
    with one_at_a_time():
        game = store.load()
        game.takeback(count)
        store.save(game)
        last = f"Last move is now {game.last_move()}" if game.moves else "Back at the start"
        return f"{last}. {game.side(game.board.turn)} to move."


@mcp.tool()
def correct(
    move_number: Annotated[int, Field(ge=1)],
    color: Literal["white", "black"],
    move: MoveText,
    heard: Heard = "",
) -> str:
    """Replace one earlier move that was recorded wrongly, and keep all later moves."""
    with one_at_a_time():
        game = store.load()
        san = game.correct(move_number, color == "white", move, heard)
        store.save(game)
        return answer(game, f"Okay, {san}")


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
def status() -> str:
    """Show the board, the moves so far and whose turn it is."""
    with one_at_a_time():
        game = store.load()
        turn = game.result() or f"{game.side(game.board.turn)} to move."
        return (
            f"{turn}\nMoves: {game.move_list()}\nFEN: {game.board.fen()}\n"
            f"Board (White is uppercase, rank 8 at the top):\n{game.board}"
        )


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
def explain() -> str:
    """Show Stockfish's score and its three best lines. Use if the user asks why,
    or asks for the second or third best move."""
    with one_at_a_time():
        game = store.load()
        if result := game.result():
            raise GameError(f"The game is over: {result}")
        lines = engine.analyse(game.board)
        return "\n".join(
            f"{i}. {line.score}: {game.board.variation_san(line.moves[:8])}"
            for i, line in enumerate(lines, 1)
        )


def main() -> None:
    try:
        mcp.run()
    finally:
        engine.close()
