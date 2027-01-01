"""End-to-end tests: a real MCP client, the real server process and real Stockfish."""

import asyncio
import json
import os
import random
import signal
import sys
from contextlib import asynccontextmanager

import chess
import chess.engine
import pytest
from mcp import Client, StdioServerParameters


@asynccontextmanager
async def connect(folder, **env):
    server = StdioServerParameters(
        command=sys.executable,
        args=["-c", "from chess_coach.server import main; main()"],
        env={
            **os.environ,
            "CHESS_GAMES_DIR": str(folder),
            "CHESS_THINK_SECONDS": "0.05",
            **env,
        },
    )
    async with Client(server) as client:

        async def call(tool, **arguments):
            result = await client.call_tool(tool, arguments)
            return result.content[0].text, bool(result.is_error)

        yield call


def saved_board(folder):
    data = json.loads((folder / "current.json").read_text())
    board = chess.Board(data["start_fen"])
    for move in data["moves"]:
        board.push_uci(move)
    return board


def random_move(board):
    return random.Random(board.fen()).choice(list(board.legal_moves))


@pytest.fixture
def weak_stockfish():
    with chess.engine.SimpleEngine.popen_uci("stockfish") as weak:
        weak.configure({"Skill Level": 0})
        yield lambda board: weak.play(board, chess.engine.Limit(depth=1)).move


@pytest.mark.parametrize("opponent", ["random", "weak stockfish"])
def test_full_game_as_black(tmp_path, opponent, weak_stockfish):
    """The tool's suggestions win a whole game as Black."""
    choose = random_move if opponent == "random" else weak_stockfish

    async def run():
        board = chess.Board()
        async with connect(tmp_path) as call:
            assert await call("new_game", my_color="black") == ("Okay.", False)
            while not board.is_game_over():
                white = board.san(choose(board))
                board.push_san(white)
                text, failed = await call("play", move=white, by="opponent")
                assert not failed and text.startswith(white + ". ")
                assert saved_board(tmp_path).fen() == board.fen()
                if board.is_game_over():
                    break
                suggestion = text.split("Play ")[1].removesuffix(".")
                board.push_san(suggestion)
                text, failed = await call("play", move="suggested", by="me")
                assert not failed and text.startswith("Okay.")
                assert saved_board(tmp_path).fen() == board.fen()
        assert board.outcome().winner == chess.BLACK
        assert text == "Okay. Checkmate. You win."

    asyncio.run(run())


def test_live_game_with_mistakes(tmp_path):
    async def run():
        async with connect(tmp_path) as call:
            assert (await call("play", move="e4", by="opponent"))[1]
            await call("new_game", my_color="black")
            await call("play", move="e4", by="opponent")
            # The user plays a move that differs from the suggestion.
            assert await call("play", move="g6", by="me") == ("Okay.", False)
            text, failed = await call("play", move="f7", by="opponent", heard="he went f7")
            assert failed and "not legal" in text
            saved = json.loads((tmp_path / "current.json").read_text())
            assert saved["problem"][0] == "he went f7" and len(saved["moves"]) == 2
            await call("play", move="d3", by="opponent", heard="he went d3")
            saved = json.loads((tmp_path / "current.json").read_text())
            assert saved["problem"] is None and saved["heard"] == ["", "", "he went d3"]
            text, failed = await call("correct", move_number=2, color="white", move="d4")
            assert not failed and text.startswith("Okay, d4. Play ")
            text, _ = await call("takeback", count=1)
            assert text == "Last move is now 1... g6. White (opponent) to move."

        # A new server process continues the same game.
        async with connect(tmp_path) as call:
            text, _ = await call("status")
            assert "Moves: 1. e4 g6\n" in text
            text, failed = await call("explain")
            assert not failed and text.count("\n") == 2
            text, failed = await call("best_move")
            assert not failed and "opponent's turn" in text

    asyncio.run(run())


def test_simultaneous_calls_do_not_lose_moves(tmp_path):
    async def run():
        async with connect(tmp_path) as call:
            await call("new_game", my_color="white")
            results = await asyncio.gather(*(call("play", move="e4", by="me") for _ in range(5)))
            assert sum(not failed for _, failed in results) == 1
            assert len(saved_board(tmp_path).move_stack) == 1

    asyncio.run(run())


def test_engine_restarts_after_a_crash(tmp_path):
    """The wrapper records the engine's process id, so only that process is killed."""
    pid_file = tmp_path / "pid"
    wrapper = tmp_path / "engine"
    wrapper.write_text(f'#!/bin/sh\necho $$ > "{pid_file}"\nexec stockfish\n')
    wrapper.chmod(0o755)

    async def run():
        async with connect(tmp_path, STOCKFISH_PATH=str(wrapper)) as call:
            await call("new_game", my_color="white")
            first = pid_file.read_text()
            os.kill(int(first), signal.SIGKILL)
            # A new position, because the tool remembers its answer for the old one.
            await call("play", move="e4", by="me")
            text, failed = await call("play", move="e5", by="opponent")
            assert not failed, text
            assert pid_file.read_text() != first

    asyncio.run(run())


def test_strength_limit(tmp_path):
    async def run():
        async with connect(tmp_path, CHESS_ELO="1500") as call:
            text, failed = await call("new_game", my_color="white")
            assert not failed and text.startswith("Okay. Play ")

    asyncio.run(run())


def test_missing_engine_gives_no_move(tmp_path):
    async def run():
        async with connect(tmp_path, STOCKFISH_PATH="/nonexistent") as call:
            await call("new_game", my_color="black")
            text, failed = await call("play", move="e4", by="opponent")
            assert failed and "e4 was recorded" in text and "Do not suggest" in text
            assert saved_board(tmp_path).move_stack == [chess.Move.from_uci("e2e4")]

    asyncio.run(run())
