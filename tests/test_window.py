import json
import os
import signal
import subprocess
import sys
import threading
import urllib.error
import urllib.request

import chess
import pytest

from chess_coach.engine import Engine
from chess_coach.game import Game, GameStore
from chess_coach.window import Window, short_score, spoken


@pytest.fixture
def window(tmp_path, monkeypatch):
    monkeypatch.setenv("CHESS_THINK_SECONDS", "0.05")
    engine = Engine()
    window = Window(GameStore(tmp_path), engine, port=0)
    threading.Thread(target=window.serve_forever, daemon=True).start()
    yield window
    window.shutdown()
    window.server_close()
    engine.close()


def request(window, path, body=None, **headers):
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(
            urllib.request.Request(window.url + path, data, headers)
        ) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def save_game(window, *moves):
    game = Game(chess.WHITE)
    for move in moves:
        game.play(move, game.my_turn, heard=f"said {move}")
    window.store.save(game)


def test_page_and_empty_state(window):
    status, page = request(window, "/")
    assert status == 200 and 'id="K"' in page
    assert request(window, "/state") == (200, '{"empty": true}')
    assert request(window, "/missing")[0] == 404


def test_state_follows_the_saved_game(window):
    save_game(window, "e4", "e5")
    state = json.loads(request(window, "/state")[1])
    assert state["pieces"]["e4"] == "P" and "e2" not in state["pieces"]
    assert state["myTurn"] and state["moves"][1] == {
        "text": "pawn e5",
        "piece": "p",
        "taken": None,
        "from": "e7",
        "to": "e5",
        "mine": False,
        "heard": "said e5",
    }


def test_state_names_the_taken_piece(window):
    # Includes en passant (exd6) and a capture that promotes (cxd8=Q).
    save_game(window, "e4", "Nf6", "e5", "d5", "exd6", "Nc6", "dxc7", "a6", "cxd8=Q", "Nxd8")
    moves = json.loads(request(window, "/state")[1])["moves"]
    assert [move["taken"] for move in moves] == [None] * 4 + ["p", None, "p", None, "q", "Q"]


def test_state_names_the_king_in_check(window):
    save_game(window, "e4", "e5", "Qh5", "Nc6")
    assert json.loads(request(window, "/state")[1])["check"] is None
    save_game(window, "e4", "e5", "Qh5", "Nc6", "Qxf7+")
    assert json.loads(request(window, "/state")[1])["check"] == "e8"


def test_undo_changes_the_saved_game_only_if_it_is_still_the_same(window):
    save_game(window, "e4", "e5")
    status, text = request(window, "/undo", {"count": 1})
    assert status == 409 and "just changed" in text
    assert request(window, "/undo", {"count": 2})[0] == 200
    assert window.store.load().move_list() == "1. e4"


def test_new_game_as_either_color_keeps_the_old_game(window):
    for color, my_turn in (("black", False), ("white", True)):
        status, text = request(window, f"/new-game/{color}", {"count": 0})
        state = json.loads(text)
        assert status == 200 and state["myColor"] == color and state["myTurn"] == my_turn
        assert state["moves"] == [] and len(state["pieces"]) == 32
    assert len(list(window.store.folder.glob("2*.json"))) == 1


def test_top_moves(window):
    save_game(window, "f3", "e5")
    status, text = request(window, "/top-moves", {"count": 2})
    top = json.loads(text)["top"]
    suggestion = window.store.load().current_suggestion()
    assert status == 200 and len(top) == 3
    assert top[0]["to"] == chess.square_name(suggestion.to_square)
    # One position keeps one answer.
    assert request(window, "/top-moves", {"count": 2})[1] == text
    save_game(window, "f3")
    assert request(window, "/top-moves", {"count": 1})[0] == 409


def test_other_websites_are_refused(window):
    save_game(window, "e4")
    assert request(window, "/undo", {"count": 1}, Origin="https://example.com")[0] == 403
    assert request(window, "/state", Host="example.com")[0] == 403
    assert request(window, "/undo", [])[0] == 400
    assert len(window.store.load().moves) == 1


def test_lock_works_between_programs(tmp_path):
    """Four programs add to one counter. Without the lock, some additions get lost."""
    code = (
        "import sys, pathlib; from chess_coach.game import GameStore\n"
        "folder = pathlib.Path(sys.argv[1]); store = GameStore(folder); n = folder / 'n'\n"
        "for _ in range(200):\n"
        "    with store.locked(): n.write_text(str(int(n.read_text()) + 1))"
    )
    (tmp_path / "n").write_text("0")
    programs = [subprocess.Popen([sys.executable, "-c", code, str(tmp_path)]) for _ in range(4)]
    assert [program.wait() for program in programs] == [0] * 4
    assert (tmp_path / "n").read_text() == "800"


def test_command_starts_and_stops(tmp_path):
    env = {
        **os.environ,
        "CHESS_GAMES_DIR": str(tmp_path),
        "CHESS_BOARD_PORT": "0",
        "BROWSER": "true",
    }
    program = subprocess.Popen(
        [sys.executable, "-u", "-c", "from chess_coach.window import main; main()"],
        env=env,
        stdout=subprocess.PIPE,
        text=True,
    )
    url = program.stdout.readline().split()[1]
    with urllib.request.urlopen(url + "/state") as response:
        assert json.load(response) == {"empty": True}
    program.send_signal(signal.SIGINT)
    assert program.wait(timeout=5) == 0


@pytest.mark.parametrize(
    ("fen", "move", "text"),
    [
        ("4k3/8/8/8/8/8/8/4K2R w K - 0 1", "e1g1", "castles kingside"),
        ("1n2k3/P7/8/8/8/8/8/4K3 w - - 0 1", "a7b8q", "pawn takes b8, becomes queen"),
    ],
)
def test_spoken_moves(fen, move, text):
    assert spoken(chess.Board(fen), chess.Move.from_uci(move)) == text


@pytest.mark.parametrize(
    ("score", "color", "text"),
    [
        ("White is ahead by 1.5 pawns", chess.WHITE, "+1.5"),
        ("White is ahead by 1.5 pawns", chess.BLACK, "-1.5"),
        ("Black mates in 2", chess.BLACK, "Black mates in 2"),
        ("about equal", chess.WHITE, "About equal"),
    ],
)
def test_short_score(score, color, text):
    assert short_score(score, color) == text
