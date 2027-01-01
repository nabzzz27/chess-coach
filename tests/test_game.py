import json

import chess
import pytest

from chess_coach.game import Game, GameError, GameStore, read_move

START = chess.STARTING_FEN


def after(*moves: str, fen: str = START, my_color: chess.Color = chess.BLACK) -> Game:
    game = Game(my_color, fen)
    for move in moves:
        game.play(move, mine=game.my_turn)
    return game


@pytest.mark.parametrize(
    ("before", "text", "expected"),
    [
        ([], "e4", "e4"),
        ([], "e2e4", "e4"),
        ([], "Pawn to e4.", "e4"),
        ([], "knight f3", "Nf3"),
        ([], "Knight to F3", "Nf3"),
        ([], "nf3", "Nf3"),
        (["e4", "d5"], "exd5", "exd5"),
        (["e4", "d5"], "e takes d5", "exd5"),
        (["e4", "d5"], "pawn takes d5", "exd5"),
        (["e4", "d5"], "E takes D5", "exd5"),
        # Both the a-pawn and the c-pawn can take, so the file must not get lost.
        (["a4", "b5", "c4", "a6"], "a takes b5", "axb5"),
        (["e4", "e5"], "bishop b5", "Bb5"),
        (["e4", "e5"], "bb5", "Bb5"),
        (["e4", "f6", "d4", "g5"], "queen h5 checkmate", "Qh5#"),
        (["e4", "e5", "Nf3", "Nc6", "Bb5", "a6"], "castles kingside", "O-O"),
        (["e4", "e5", "Nf3", "Nc6", "Bb5", "a6"], "0-0", "O-O"),
        (["e4", "a6", "e5", "d5"], "exd6", "exd6"),
    ],
)
def test_reads_typed_and_spoken_moves(before, text, expected):
    board = after(*before).board
    assert board.san(read_move(board, text)) == expected


@pytest.mark.parametrize(
    ("before", "text", "message"),
    [
        (["e4"], "f7", "own pawn is on f7"),
        ([], "Bc4", "path to c4 is blocked"),
        (["e4", "e5"], "e5", "occupied"),
        ([], "Nxf3", "nothing to take on f3"),
        # The e-pawn could step to e5, but the d-pawn has nothing to take there.
        (["e4", "e6", "a3", "d6", "a4"], "dxe5", "nothing to take on e5"),
        ([], "O-O", "cannot castle"),
        ([], "castle", "kingside or queenside"),
        ([], "e2e5", "not legal"),
        ([], "e7e5", "no piece on e7"),
        ([], "banana", "Could not read"),
        ([], "", "Could not read"),
        (["e4", "f6", "Nc3", "d6", "Qh5+"], "a6", "Black is in check"),
        (["e4", "e5", "Nf3", "d6", "Bb5+", "Nc6", "d4"], "Nxd4", "king in check"),
        (["Nf3", "a6", "d3", "b6"], "Nd2", "Nbd2 or Nfd2"),
    ],
)
def test_rejected_move_changes_nothing(before, text, message):
    game = after(*before)
    fen, moves = game.board.fen(), list(game.moves)
    with pytest.raises(GameError) as error:
        game.play(text, mine=game.my_turn)
    # The order in which choices are listed does not matter.
    if " or N" in message:
        assert all(choice in str(error.value) for choice in message.split(" or "))
    else:
        assert message in str(error.value)
    assert (game.board.fen(), game.moves) == (fen, moves)


def test_misheard_square_offers_the_likely_move():
    # Black wants Bg7, and speech recognition hears f7.
    game = after("e4", "g6", "d4")
    with pytest.raises(GameError, match=r"Did you mean .*Bg7"):
        game.play("bishop f7", mine=True)


def test_missing_piece_name_offers_the_piece():
    game = after("e4", "e5", "Nf3", "d6", "d4")
    with pytest.raises(GameError, match=r"Did you mean Be6"):
        game.play("e6", mine=True)


def test_game_saved_without_heard_words_still_loads(tmp_path):
    store = GameStore(tmp_path)
    store.current.write_text(
        json.dumps({"my_color": "white", "start_fen": START, "moves": ["e2e4"], "suggestion": None})
    )
    assert store.load().heard == [""]


def test_promotion_needs_a_piece():
    board = chess.Board("8/4P1k1/8/8/8/8/8/K7 w - - 0 1")
    with pytest.raises(GameError, match="To which piece"):
        read_move(board, "e8")
    assert read_move(board, "e8=Q").promotion == chess.QUEEN
    assert read_move(board, "e8 knight").promotion == chess.KNIGHT
    assert read_move(board, "e7e8r").promotion == chess.ROOK


def test_wrong_side_is_rejected():
    game = after("e4")
    with pytest.raises(GameError, match=r"Black \(you\) to move.*1\. e4.*missed"):
        game.play("d4", mine=False)


def test_suggestion_is_played_only_on_request_and_only_in_its_position():
    game = after("e4")
    game.suggestion = (game.board.fen(), chess.Move.from_uci("e7e5"))
    assert len(game.moves) == 1
    game.play("c5", mine=True)
    game.play("Nf3", mine=False)
    with pytest.raises(GameError, match="no suggestion"):
        game.play("suggested", mine=True)
    game.takeback(2)
    assert game.play("suggested", mine=True) == "e5"


def test_takeback():
    game = after("e4", "e5", "Nf3")
    game.takeback(2)
    assert game.last_move() == "1. e4"
    with pytest.raises(GameError, match="Only 1"):
        game.takeback(2)
    assert len(game.moves) == 1


def test_correct_keeps_later_moves():
    game = after("e4", "e5", "Nf3", "Nc6")
    game.correct(1, chess.BLACK, "d6")
    assert game.move_list() == "1. e4 d6 2. Nf3 Nc6"
    assert game.board.fen() == after("e4", "d6", "Nf3", "Nc6").board.fen()


def test_failed_correction_changes_nothing():
    game = after("e4", "d5", "exd5")
    before = game.board.fen()
    with pytest.raises(GameError, match="does not fit"):
        game.correct(1, chess.BLACK, "e5")
    assert game.board.fen() == before


def test_correct_refuses_a_different_piece_on_the_same_squares():
    # With Bd7 instead of Nd7, "d7 to b6" would no longer be a knight move.
    game = after("e4", "d6", "d4", "Nd7", "a3", "Nb6")
    with pytest.raises(GameError, match=r"3\.\.\. Nb6"):
        game.correct(2, chess.BLACK, "Bd7")


def test_result():
    assert after("f3", "e5", "g4", "Qh4").result() == "Checkmate. You win."
    game = after("f3", "e5", "g4", "Qh4", my_color=chess.WHITE)
    assert game.result() == "Checkmate. You lose."
    with pytest.raises(GameError, match="over"):
        game.play("a3", mine=True)


def test_invalid_position():
    for fen in ("nonsense", "8/8/8/8/8/8/8/8 w - - 0 1"):
        with pytest.raises(GameError, match="Invalid position"):
            Game(chess.WHITE, fen)


def test_store_survives_restart_and_keeps_old_games(tmp_path):
    store = GameStore(tmp_path)
    with pytest.raises(GameError, match="No game yet"):
        store.load()
    game = after("e4", "c5")
    game.suggestion = (game.board.fen(), chess.Move.from_uci("g1f3"))
    store.save(game)
    loaded = GameStore(tmp_path).load()
    assert loaded == game
    assert loaded.board.fen() == game.board.fen()
    store.archive()
    assert len(list(tmp_path.glob("*.json"))) == 1
    store.current.write_text("{")
    with pytest.raises(GameError, match="cannot be read"):
        store.load()
