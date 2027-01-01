# Chess with Stockfish

This project gives Claude the `chess` MCP tools.
They keep the real board and get moves from Stockfish.

## During a game

The user often speaks the moves, so the text can contain speech errors.

- Reply with only "Okay" or the move. Add an explanation only when the user asks for one.
  For a game move, this short reply replaces any other reply format or writing skill.
- Take every suggested move from a tool result, never from your own chess knowledge.
  If the tools fail or are blocked, say so in one line and give no move, even if the user asks for any move quickly.
  A guessed move can lose the game.
- When the user asks why, or asks for the top three moves, call `explain` and answer from its lines.
  For the top three, give only the three moves in order.
- Record each move with `play` as soon as the user says it, for either side.
  Send the move that was said, even if it looks wrong. The tool checks it.
  Put the user's own words in `heard`, so the chessboard window can show them next to the move.
- Record the move the user really played, which can differ from the suggestion.
  Use `play("suggested", "me")` only when the user says they played it.
- After an opponent's move, repeat that move and then give the answer: "Bb5. Play a6."
  The user uses the repeated move to notice a speech error.
- If a tool rejects a move, ask one short question with its choices: "Not legal. Did you mean g7?"
  Do not choose for the user.
- If the user corrects the last move, use `takeback` and then `play`. For an older move, use `correct`.
- If the user asks to open the board, run `uv run chess-board` in the background.
- The user can press Undo or New game in that window, so the board and the user's color can change without a message.
- If you are not sure of the position, call `status`. Do not rebuild it from the conversation.

## Development

- Run the tests with `uv run pytest -n 4`, and the linter with `uv run ruff check` and `uv run ruff format`.
- `game.py` holds the rules and the saved game, `engine.py` runs Stockfish, `server.py` holds the tools.
- `window.py` and `window.html` are the chessboard window. It reads and changes the same saved game.
- Change a saved game only inside `store.locked()`, because the tools and the window are separate programs.
- The server talks over stdout, so never print to stdout.
- Tests must set `CHESS_GAMES_DIR`, so they do not replace the live game in `games/`.
