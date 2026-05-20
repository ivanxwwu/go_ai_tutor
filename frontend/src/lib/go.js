export const BOARD_SIZE = 19;
export const LETTERS = "ABCDEFGHJKLMNOPQRST".split("");
export const STAR_POINTS = [
  [3, 3],
  [9, 3],
  [15, 3],
  [3, 9],
  [9, 9],
  [15, 9],
  [3, 15],
  [9, 15],
  [15, 15],
];

export function percent(index) {
  return `${(index / (BOARD_SIZE - 1)) * 100}%`;
}

export function pointKey(x, y) {
  return `${x},${y}`;
}

export function coordinate(x, y) {
  return `${LETTERS[x]}${BOARD_SIZE - y}`;
}

export function colorLabel(color) {
  return color === "black" ? "黑棋" : "白棋";
}

export function nextColorForGame(moves = [], handicapCount = 0) {
  const count = Number(handicapCount) || 0;
  if (count >= 2) {
    return moves.length % 2 === 0 ? "white" : "black";
  }
  return moves.length % 2 === 0 ? "black" : "white";
}

export function movePointLabel(move) {
  if (move?.is_pass) {
    return "停一手";
  }
  if (move?.is_resign) {
    return "认输";
  }
  return move?.coord || "-";
}

export function emptyBoard() {
  return Array.from({ length: BOARD_SIZE }, () =>
    Array.from({ length: BOARD_SIZE }, () => null),
  );
}

export function isValidBoard(board) {
  return (
    Array.isArray(board) &&
    board.length === BOARD_SIZE &&
    board.every((row) => Array.isArray(row) && row.length === BOARD_SIZE)
  );
}

export function boardFromMoves(moves = [], setupStones = []) {
  const latestSnapshot = moves.at(-1)?.board_snapshot;
  if (isValidBoard(latestSnapshot)) {
    return latestSnapshot;
  }

  const board = emptyBoard();
  setupStones.forEach((stone) => {
    if (
      Number.isInteger(stone.x) &&
      Number.isInteger(stone.y) &&
      stone.x >= 0 &&
      stone.x < BOARD_SIZE &&
      stone.y >= 0 &&
      stone.y < BOARD_SIZE &&
      (stone.color === "black" || stone.color === "white")
    ) {
      board[stone.y][stone.x] = stone.color;
    }
  });

  moves.forEach((move) => {
    if (move.is_pass || move.is_resign || move.x == null || move.y == null) {
      return;
    }

    board[move.y][move.x] = move.color;
    (move.captured_stones || []).forEach((stone) => {
      if (stone.x != null && stone.y != null) {
        board[stone.y][stone.x] = null;
      }
    });
  });
  return board;
}

export function cloneBoard(board) {
  return board.map((row) => [...row]);
}

export function neighborsOf(x, y) {
  return [
    [x - 1, y],
    [x + 1, y],
    [x, y - 1],
    [x, y + 1],
  ].filter(([nx, ny]) => nx >= 0 && nx < BOARD_SIZE && ny >= 0 && ny < BOARD_SIZE);
}

export function collectGroup(board, startX, startY) {
  const color = board[startY]?.[startX];
  if (!color) {
    return [];
  }

  const group = [];
  const seen = new Set();
  const stack = [[startX, startY]];
  while (stack.length > 0) {
    const [x, y] = stack.pop();
    const key = pointKey(x, y);
    if (seen.has(key) || board[y][x] !== color) {
      continue;
    }

    seen.add(key);
    group.push({ x, y, color, coord: coordinate(x, y) });
    neighborsOf(x, y).forEach(([nx, ny]) => {
      if (board[ny][nx] === color) {
        stack.push([nx, ny]);
      }
    });
  }
  return group;
}

export function groupLibertyCount(board, group) {
  const liberties = new Set();
  group.forEach(({ x, y }) => {
    neighborsOf(x, y).forEach(([nx, ny]) => {
      if (!board[ny][nx]) {
        liberties.add(pointKey(nx, ny));
      }
    });
  });
  return liberties.size;
}

export function playLocalMove(board, x, y, color) {
  if (!board?.[y] || board[y][x]) {
    return { ok: false, error: "该点已有棋子。" };
  }

  const nextBoard = cloneBoard(board);
  const opponent = color === "black" ? "white" : "black";
  const capturedStones = [];
  nextBoard[y][x] = color;

  neighborsOf(x, y).forEach(([nx, ny]) => {
    if (nextBoard[ny][nx] !== opponent) {
      return;
    }

    const opponentGroup = collectGroup(nextBoard, nx, ny);
    if (groupLibertyCount(nextBoard, opponentGroup) > 0) {
      return;
    }

    opponentGroup.forEach((stone) => {
      nextBoard[stone.y][stone.x] = null;
      capturedStones.push(stone);
    });
  });

  const ownGroup = collectGroup(nextBoard, x, y);
  if (groupLibertyCount(nextBoard, ownGroup) === 0) {
    return { ok: false, error: "自杀禁入：该点落子后本方棋串无气。" };
  }

  return {
    ok: true,
    board: nextBoard,
    capturedStones,
  };
}

export function boardStoneCounts(board) {
  return board.reduce(
    (counts, row) => {
      row.forEach((value) => {
        if (value === "black") {
          counts.black += 1;
        }
        if (value === "white") {
          counts.white += 1;
        }
      });
      return counts;
    },
    { black: 0, white: 0 },
  );
}
