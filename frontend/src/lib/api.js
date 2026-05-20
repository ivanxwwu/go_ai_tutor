const API_BASE = "/api";

async function request(path, options = {}) {
  const { timeoutMs, headers, signal, ...fetchOptions } = options;
  const controller = timeoutMs ? new AbortController() : null;
  const timeoutId = timeoutMs
    ? window.setTimeout(() => controller.abort(), timeoutMs)
    : null;

  try {
    const response = await fetch(`${API_BASE}${path}`, {
      headers: {
        "Content-Type": "application/json",
        ...(headers || {}),
      },
      signal: signal || controller?.signal,
      ...fetchOptions,
    });

    const isJson = response.headers
      .get("content-type")
      ?.includes("application/json");
    const body = isJson ? await response.json() : null;

    if (!response.ok) {
      throw new Error(body?.message || body?.error || `request_failed_${response.status}`);
    }

    return body;
  } catch (err) {
    if (err?.name === "AbortError") {
      throw new Error("request_timeout");
    }
    throw err;
  } finally {
    if (timeoutId) {
      window.clearTimeout(timeoutId);
    }
  }
}

export function createGame(metadata = {}) {
  return request("/games", {
    method: "POST",
    body: JSON.stringify(metadata),
  });
}

export function fetchGame(gameId) {
  return request(`/games/${gameId}`);
}

export function fetchPositionJudgment(gameId) {
  return request(`/games/${gameId}/position`, { timeoutMs: 180000 });
}

export function fetchKataGoAnalysis(gameId, options = {}) {
  const params = new URLSearchParams();
  if (options.topN) {
    params.set("top_n", String(options.topN));
  }
  if (options.maxVisits) {
    params.set("max_visits", String(options.maxVisits));
  }
  if (Array.isArray(options.turns) && options.turns.length) {
    params.set("turns", options.turns.join(","));
  }
  if (options.includeInitial) {
    params.set("include_initial", "1");
  }
  const query = params.toString();
  if (Array.isArray(options.moves)) {
    return request(`/games/${gameId}/katago-analysis${query ? `?${query}` : ""}`, {
      method: "POST",
      body: JSON.stringify({ moves: options.moves }),
      timeoutMs: 300000,
    });
  }
  return request(`/games/${gameId}/katago-analysis${query ? `?${query}` : ""}`, {
    timeoutMs: 300000,
  });
}

export function reviewSingleMove(gameId, moves, targetIndex) {
  return request(`/games/${gameId}/single-move-review`, {
    method: "POST",
    body: JSON.stringify({
      moves,
      target_index: targetIndex,
    }),
    timeoutMs: 180000,
  });
}

export function reviewWholeGame(gameId, moves, options = {}) {
  const params = new URLSearchParams();
  params.set("top_n", String(options.topN || 8));
  params.set("max_visits", String(options.maxVisits || 30));
  params.set("max_problem_count", String(options.maxProblemCount || 300));
  return request(`/games/${gameId}/whole-game-review?${params.toString()}`, {
    method: "POST",
    body: JSON.stringify({ moves }),
    timeoutMs: 900000,
  });
}

export function fetchSgfTree(gameId) {
  return request(`/games/${gameId}/sgf-tree`);
}

export function fetchAiHint(gameId) {
  return request(`/games/${gameId}/ai-hint`);
}

export function playAiMove(gameId) {
  return request(`/games/${gameId}/ai-move`, { method: "POST" });
}

export function exportSgf(gameId) {
  return request(`/games/${gameId}/sgf`);
}

export function importSgf(sgf) {
  return request("/games/import-sgf", {
    method: "POST",
    body: JSON.stringify({ sgf }),
  });
}

export function setDeadStones(gameId, stones) {
  return request(`/games/${gameId}/dead-stones`, {
    method: "POST",
    body: JSON.stringify({ stones }),
  });
}

export function confirmScore(gameId, color) {
  return request(`/games/${gameId}/confirm-score`, {
    method: "POST",
    body: JSON.stringify({ color }),
  });
}

export function disputeScoring(gameId, reason) {
  return request(`/games/${gameId}/scoring-dispute`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

export function playMove(gameId, x, y, timeSpentMs = 0, parentMoveId) {
  const payload = { x, y, time_spent_ms: timeSpentMs };
  if (parentMoveId !== undefined) {
    payload.parent_move_id = parentMoveId;
  }
  return request(`/games/${gameId}/moves`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateMoveComment(gameId, moveId, comment) {
  return request(`/games/${gameId}/moves/${moveId}/comment`, {
    method: "POST",
    body: JSON.stringify({ comment }),
  });
}

export function updateSgfNodeComment(gameId, path, comment) {
  return request(`/games/${gameId}/sgf-node-comment`, {
    method: "POST",
    body: JSON.stringify({ path, comment }),
  });
}

export function passMove(gameId, timeSpentMs = 0) {
  return request(`/games/${gameId}/pass`, {
    method: "POST",
    body: JSON.stringify({ time_spent_ms: timeSpentMs }),
  });
}

export function resignGame(gameId, timeSpentMs = 0) {
  return request(`/games/${gameId}/resign`, {
    method: "POST",
    body: JSON.stringify({ time_spent_ms: timeSpentMs }),
  });
}

export function undoMove(gameId) {
  return request(`/games/${gameId}/undo`, { method: "POST" });
}

export function undoTurn(gameId) {
  return request(`/games/${gameId}/undo-turn`, { method: "POST" });
}

export function clearMoves(gameId) {
  return request(`/games/${gameId}/moves`, { method: "DELETE" });
}
