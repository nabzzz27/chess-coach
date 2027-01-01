# Chess with Stockfish

Tell Claude the moves of your game, and Stockfish picks your answers.
A local tool keeps the real board, so Claude does not have to remember it.

## Start a game

1. Open Claude Code in this folder and approve the `chess` server the first time.
2. Leave plan mode with Shift+Tab, because plan mode blocks the tools.
3. Optional: type `/voice` to speak your moves.
4. Say "New game, I'm black."

## Open the chessboard

Run `uv run chess-board` in this folder, or ask Claude to open the board.
The board opens in your browser and follows the game while you talk.

- The conversation shows each move with the words Claude heard: your moves on the right, your opponent's on the left.
  When a piece is taken, its picture appears next to the square.
- **Undo** takes back the last move in the same game Claude uses.
- **New game** asks if you play White or Black, and puts your side at the bottom. The old game is kept in `games/`.
- A king in check glows red.
- **Flip board** turns the board around. Your own side starts at the bottom, also when you play Black.
- **Top 3 moves** are always at the top right on your turn, with numbered arrows on the board. The best one is orange.
  A score of +1.5 means that you are 1.5 pawns ahead.

Press Ctrl+C in the terminal to stop it.

## During the game

| You say | Claude does |
|---|---|
| "He played bishop b5" | Records it, repeats it and gives your best move |
| "Played it" | Records the suggested move |
| "I played g6 instead" | Records the move you really played |
| "No, he played knight c3" | Takes the wrong move back and records the right one |
| "His second move was d3, not d4" | Corrects that move and keeps the later ones |
| "Undo" | Takes the last move back |
| "What are the top three moves?" | Lists them with their scores |
| "Why?" | Explains with Stockfish's score and lines |

Listen to the repeated move.
The tool rejects illegal moves, but it cannot know that a legal move was misheard.

The game is saved in `games/current.json` after every move, so you can close Claude and continue later.

## Settings

Set these environment variables before you start Claude Code.

| Variable | Default | Meaning |
|---|---|---|
| `CHESS_THINK_SECONDS` | `1` | Thinking time for each move |
| `CHESS_ELO` | full strength | Limits Stockfish's playing strength, for example `1800` |
| `STOCKFISH_PATH` | found automatically | Location of the Stockfish program |
| `CHESS_BOARD_PORT` | `8766` | Port for the chessboard window |
| `CHESS_GAMES_DIR` | `games/` | Where games are saved |

## Set up on another Mac

1. Run `brew install stockfish uv`.
2. Run `uv sync` in this folder.
3. Run `uv run pytest -n 4` to check that everything works.
