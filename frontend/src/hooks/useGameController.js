import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  clearMoves,
  confirmScore,
  createGame,
  disputeScoring,
  exportSgf as exportSgfRequest,
  fetchAiHint,
  fetchGame,
  fetchKataGoAnalysis,
  fetchPositionJudgment,
  fetchSgfTree,
  importSgf as importSgfRequest,
  playAiMove,
  passMove,
  playMove,
  resignGame,
  reviewSingleMove,
  reviewWholeGame,
  undoTurn,
  updateMoveComment,
  updateSgfNodeComment,
} from "../lib/api.js";
import {
  boardFromMoves,
  coordinate,
  nextColorForGame,
  playLocalMove,
} from "../lib/go.js";

const STORAGE_KEY = "go-ai-tutor-game-id";
const DEFAULT_GAME_METADATA = {
  game_mode: "classroom",
  ko_rule: "simple_ko",
  player_color: "black",
  rule_set: "chinese",
};

function downloadTextFile(filename, text, mimeType) {
  const blob = new Blob([text], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

function isFilePickerCanceled(err) {
  return err?.name === "AbortError";
}

async function saveSgfWithPicker(filename, text) {
  const mimeType = "application/x-go-sgf;charset=utf-8";
  if (typeof window !== "undefined" && "showSaveFilePicker" in window) {
    const handle = await window.showSaveFilePicker({
      id: "go-ai-tutor-sgf-export",
      suggestedName: filename,
      types: [
        {
          description: "SGF 文件",
          accept: { "text/plain": [".sgf"] },
        },
      ],
    });
    const writable = await handle.createWritable();
    await writable.write(new Blob([text], { type: mimeType }));
    await writable.close();
    return { method: "picker", filename: handle.name || filename };
  }

  downloadTextFile(filename, text, mimeType);
  return { method: "download", filename };
}

function isAiGameMode(game) {
  return game?.game_mode === "ai_game" || game?.game_mode === "ai_tutor";
}

function shouldAutoAiMove(game) {
  return (
    isAiGameMode(game) &&
    game.next_color !== (game.player_color || "black") &&
    !game.ended_at &&
    game.scoring_status !== "confirming"
  );
}

function shouldLoadSgfTree(game) {
  const variationCount = game?.sgf_import_summary?.variation_count || 0;
  const persistedVariationCount = game?.move_tree?.variation_count || 0;
  return Boolean(game?.id && (variationCount > 0 || persistedVariationCount > 0));
}

function nodeAtPath(root, path = []) {
  let current = root || null;
  for (const index of path) {
    current = current?.children?.[index] || null;
    if (!current) {
      return null;
    }
  }
  return current;
}

function validPathForTree(root, path = []) {
  return Array.isArray(path) && Boolean(nodeAtPath(root, path));
}

function movesForPath(root, path = []) {
  const moves = [];
  let current = root || null;
  const currentPath = [];
  for (const index of path) {
    currentPath.push(index);
    current = current?.children?.[index] || null;
    if (!current) {
      break;
    }
    if (current.move) {
      moves.push({
        ...current.move,
        sgf_path: current.move.sgf_path || [...currentPath],
      });
    }
  }
  return moves;
}

function firstChildPath(node) {
  const path = [];
  let current = node || null;
  while (current?.children?.length) {
    path.push(0);
    current = current.children[0];
  }
  return path;
}

function movePathBy(root, path = [], delta = 0) {
  if (!root) {
    return [];
  }
  if (delta < 0) {
    return path.slice(0, Math.max(0, path.length + delta));
  }

  const nextPath = [...path];
  let current = nodeAtPath(root, nextPath);
  let steps = delta;
  while (steps > 0 && current?.children?.length) {
    nextPath.push(0);
    current = current.children[0];
    steps -= 1;
  }
  return nextPath;
}

export function useGameController() {
  const [game, setGame] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [positionJudgment, setPositionJudgment] = useState(null);
  const [positionLoading, setPositionLoading] = useState(false);
  const [positionStartedAt, setPositionStartedAt] = useState(null);
  const [aiHint, setAiHint] = useState(null);
  const [aiThinking, setAiThinking] = useState(null);
  const [katagoAnalysis, setKataGoAnalysis] = useState(null);
  const [katagoAnalysisLoading, setKataGoAnalysisLoading] = useState(false);
  const [katagoAnalysisStartedAt, setKataGoAnalysisStartedAt] = useState(null);
  const [singleMoveReview, setSingleMoveReview] = useState(null);
  const [singleMoveReviewLoading, setSingleMoveReviewLoading] = useState(false);
  const [singleMoveReviewStartedAt, setSingleMoveReviewStartedAt] = useState(null);
  const [wholeGameReview, setWholeGameReview] = useState(null);
  const [wholeGameReviewLoading, setWholeGameReviewLoading] = useState(false);
  const [wholeGameReviewStartedAt, setWholeGameReviewStartedAt] = useState(null);
  const [showPosition, setShowPosition] = useState(false);
  const [viewMoveNumber, setViewMoveNumber] = useState(0);
  const [sgfTree, setSgfTree] = useState(null);
  const [sgfReplayPath, setSgfReplayPath] = useState([]);
  const [researchSession, setResearchSession] = useState(null);
  const turnStartedAtRef = useRef(Date.now());
  const [clockTick, setClockTick] = useState(Date.now());

  const resetTurnClock = useCallback(() => {
    const now = Date.now();
    turnStartedAtRef.current = now;
    setClockTick(now);
  }, []);

  const currentTurnElapsedMs = useCallback(
    () => Math.max(0, Date.now() - turnStartedAtRef.current),
    [],
  );

  useEffect(() => {
    const timer = window.setInterval(() => setClockTick(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const loadPositionJudgment = useCallback(async (gameId) => {
    if (!gameId) {
      return null;
    }

    setPositionLoading(true);
    setPositionStartedAt(Date.now());
    try {
      const judgment = await fetchPositionJudgment(gameId);
      setPositionJudgment(judgment);
      return judgment;
    } catch (err) {
      setError(err.message === "request_timeout" ? "形势判断超时，请稍后重试。" : err.message || "形势判断失败");
      return null;
    } finally {
      setPositionLoading(false);
      setPositionStartedAt(null);
    }
  }, []);

  const loadSgfTreeForGame = useCallback(async (currentGame, options = {}) => {
    if (!shouldLoadSgfTree(currentGame)) {
      setSgfTree(null);
      setSgfReplayPath([]);
      return null;
    }

    try {
      const tree = await fetchSgfTree(currentGame.id);
      if (tree?.available) {
        setSgfTree(tree);
        setSgfReplayPath((currentPath) => {
          const preferredPath = Array.isArray(options.preferredPath)
            ? options.preferredPath
            : null;
          const currentTreePath = Array.isArray(tree.current_path)
            ? tree.current_path
            : null;
          const candidates = [
            preferredPath,
            currentTreePath,
            currentPath,
            [],
          ].filter((path) => Array.isArray(path));
          return candidates.find((path) => validPathForTree(tree.root, path)) || [];
        });
      } else {
        setSgfTree(null);
        setSgfReplayPath([]);
      }
      return tree;
    } catch (err) {
      setSgfTree(null);
      setSgfReplayPath([]);
      setError(err.message || "SGF分支加载失败");
      return null;
    }
  }, []);

  const ensureGame = useCallback(async () => {
    setLoading(true);
    setError("");
    setNotice("");

    try {
      const savedGameId = localStorage.getItem(STORAGE_KEY);
      if (savedGameId) {
        try {
          const existingGame = await fetchGame(savedGameId);
          setGame(existingGame);
          setViewMoveNumber(existingGame.moves.length);
          resetTurnClock();
          return existingGame;
        } catch {
          localStorage.removeItem(STORAGE_KEY);
        }
      }

      const newGame = await createGame(DEFAULT_GAME_METADATA);
      localStorage.setItem(STORAGE_KEY, newGame.id);
      setGame(newGame);
      setViewMoveNumber(newGame.moves.length);
      resetTurnClock();
      return newGame;
    } catch (err) {
      setError(err.message || "后端连接失败");
      return null;
    } finally {
      setLoading(false);
    }
  }, [resetTurnClock]);

  useEffect(() => {
    ensureGame();
  }, [ensureGame]);

  useEffect(() => {
    setResearchSession(null);
    setKataGoAnalysis(null);
    setSingleMoveReview(null);
    setWholeGameReview(null);
  }, [game?.id]);

  useEffect(() => {
    const moveCount = game?.moves?.length || 0;
    setViewMoveNumber((current) => Math.min(current, moveCount));
  }, [game?.moves?.length]);

  useEffect(() => {
    if (!game) {
      setSgfTree(null);
      setSgfReplayPath([]);
      return;
    }
    loadSgfTreeForGame(game);
  }, [
    game?.id,
    game?.sgf_import_summary?.variation_count,
    game?.move_tree?.variation_count,
    game?.current_move_id,
    loadSgfTreeForGame,
  ]);

  useEffect(() => {
    if (!game?.ended_at || viewMoveNumber !== game.moves.length) {
      return;
    }
    setShowPosition(true);
    loadPositionJudgment(game.id);
  }, [game?.ended_at, game?.id, game?.moves.length, loadPositionJudgment, viewMoveNumber]);

  const updateGameAndMaybePosition = useCallback(
    async (nextGame, options = {}) => {
      const autoAi = options.autoAi !== false;
      const shouldShowPosition = options.showPosition ?? showPosition;
      let currentGame = nextGame;
      const commitGame = async (gameToCommit) => {
        setGame(gameToCommit);
        setViewMoveNumber(gameToCommit.moves.length);
        resetTurnClock();
        if (shouldShowPosition || gameToCommit?.ended_at) {
          setShowPosition(true);
          await loadPositionJudgment(gameToCommit.id);
        } else {
          setShowPosition(false);
          setPositionJudgment(null);
        }
      };

      setAiHint(null);
      await commitGame(currentGame);
      if (autoAi && shouldAutoAiMove(currentGame)) {
        setAiThinking({
          color: currentGame.next_color,
          number: currentGame.moves.length + 1,
          startedAt: Date.now(),
        });
        try {
          const result = await playAiMove(currentGame.id);
          currentGame = result.game;
          await commitGame(currentGame);
        } catch (err) {
          setError(err.message || "AI落子失败");
        } finally {
          setAiThinking(null);
        }
      }
      return currentGame;
    },
    [loadPositionJudgment, resetTurnClock, showPosition],
  );

  const sgfReplayAvailable = Boolean(sgfTree?.available && sgfTree?.root?.children?.length);
  const sgfReplayNode = useMemo(
    () => nodeAtPath(sgfTree?.root, sgfReplayPath),
    [sgfReplayPath, sgfTree],
  );
  const sgfReplayMoves = useMemo(
    () => movesForPath(sgfTree?.root, sgfReplayPath),
    [sgfReplayPath, sgfTree],
  );
  const sgfReplayBranches = sgfReplayNode?.children || [];
  const sgfReplayTotalMoves = sgfTree?.summary?.max_depth || sgfReplayMoves.length;
  const sgfReplayMainlinePath = sgfTree?.mainline_path || [];

  const handleAiHint = useCallback(async () => {
    if (!game || busy || game.game_mode !== "ai_tutor") {
      return null;
    }
    if (viewMoveNumber !== game.moves.length) {
      setError("AI支招需要在最后一步查看。");
      return null;
    }

    setBusy(true);
    setError("");
    try {
      const hint = await fetchAiHint(game.id);
      setAiHint(hint);
      return hint;
    } catch (err) {
      setError(err.message || "AI支招失败");
      return null;
    } finally {
      setBusy(false);
    }
  }, [busy, game, viewMoveNumber]);

  const handleKataGoAnalysis = useCallback(async (movesToAnalyze = null) => {
    if (!game || katagoAnalysisLoading) {
      return null;
    }

    const visibleMoves = Array.isArray(movesToAnalyze) ? movesToAnalyze : game.moves || [];
    const analysisMoves = visibleMoves.map((move, index) => ({
      number: move.number || index + 1,
      color: move.color,
      coord: move.coord,
      is_pass: Boolean(move.is_pass),
      is_resign: Boolean(move.is_resign),
    }));
    const turn = analysisMoves.length;

    setKataGoAnalysisLoading(true);
    setKataGoAnalysisStartedAt(Date.now());
    setError("");
    try {
      const result = await fetchKataGoAnalysis(game.id, {
        moves: analysisMoves,
        turns: [turn],
        topN: 5,
        maxVisits: 80,
      });
      setKataGoAnalysis(result);
      return result;
    } catch (err) {
      setError(err.message === "request_timeout" ? "AI推荐分析超时，请稍后重试。" : err.message || "AI推荐分析失败");
      return null;
    } finally {
      setKataGoAnalysisLoading(false);
      setKataGoAnalysisStartedAt(null);
    }
  }, [game, katagoAnalysisLoading]);

  const handleSingleMoveReview = useCallback(async (movesToAnalyze = null, targetIndex = -1) => {
    if (!game || singleMoveReviewLoading) {
      return null;
    }

    const visibleMoves = Array.isArray(movesToAnalyze) ? movesToAnalyze : game.moves || [];
    if (targetIndex < 0 || targetIndex >= visibleMoves.length) {
      setError("请选择一手棋再让 AI 讲解。");
      return null;
    }

    const reviewMoves = visibleMoves.map((move, index) => ({
      id: move.id,
      parent_move_id: move.parent_move_id,
      number: move.number || index + 1,
      color: move.color,
      x: move.x,
      y: move.y,
      coord: move.coord,
      is_pass: Boolean(move.is_pass),
      is_resign: Boolean(move.is_resign),
      captured_stones: move.captured_stones || [],
      comment: move.comment || "",
      time_spent_ms: move.time_spent_ms ?? null,
      created_at: move.created_at,
    }));

    setSingleMoveReviewLoading(true);
    setSingleMoveReviewStartedAt(Date.now());
    setError("");
    try {
      const result = await reviewSingleMove(game.id, reviewMoves, targetIndex);
      setSingleMoveReview(result);
      return result;
    } catch (err) {
      setError(err.message === "request_timeout" ? "AI讲解超时，请稍后重试。" : err.message || "AI讲解失败");
      return null;
    } finally {
      setSingleMoveReviewLoading(false);
      setSingleMoveReviewStartedAt(null);
    }
  }, [game, singleMoveReviewLoading]);

  const handleWholeGameReview = useCallback(async (movesToAnalyze = null) => {
    if (!game || wholeGameReviewLoading) {
      return null;
    }

    const visibleMoves = Array.isArray(movesToAnalyze) ? movesToAnalyze : game.moves || [];
    if (visibleMoves.length === 0) {
      setError("当前没有可整盘复盘的落子。");
      return null;
    }

    const reviewMoves = visibleMoves.map((move, index) => ({
      id: move.id,
      parent_move_id: move.parent_move_id,
      number: move.number || index + 1,
      color: move.color,
      x: move.x,
      y: move.y,
      coord: move.coord,
      is_pass: Boolean(move.is_pass),
      is_resign: Boolean(move.is_resign),
      captured_stones: move.captured_stones || [],
      comment: move.comment || "",
      time_spent_ms: move.time_spent_ms ?? null,
      created_at: move.created_at,
    }));

    setWholeGameReviewLoading(true);
    setWholeGameReviewStartedAt(Date.now());
    setError("");
    try {
      const result = await reviewWholeGame(game.id, reviewMoves, {
        topN: 8,
        maxVisits: 30,
        maxProblemCount: 300,
      });
      setWholeGameReview(result);
      return result;
    } catch (err) {
      setError(err.message === "request_timeout" ? "整盘复盘超时，请稍后重试。" : err.message || "整盘复盘失败");
      return null;
    } finally {
      setWholeGameReviewLoading(false);
      setWholeGameReviewStartedAt(null);
    }
  }, [game, wholeGameReviewLoading]);

  const handlePlay = useCallback(
    async (x, y) => {
      if (researchSession) {
        if (!game || busy) {
          return;
        }

        const activeResearchMoves = researchSession.moves.slice(0, researchSession.viewMoveNumber);
        const currentMoves = [...researchSession.baseMoves, ...activeResearchMoves];
        const board = boardFromMoves(currentMoves, game.setup_stones || []);
        const color = nextColorForGame(currentMoves, game.handicap_count || 0);
        const localMove = playLocalMove(board, x, y, color);
        if (!localMove.ok) {
          setError(localMove.error || "研究落子失败");
          return;
        }

        const researchNumber = researchSession.viewMoveNumber + 1;
        const createdAt = new Date().toISOString();
        const move = {
          id: `research-${createdAt}-${researchNumber}`,
          parent_move_id: currentMoves.at(-1)?.id || null,
          number: researchSession.baseMoves.length + researchNumber,
          research_number: researchNumber,
          is_research: true,
          x,
          y,
          coord: coordinate(x, y),
          color,
          is_pass: false,
          is_resign: false,
          captured_stones: localMove.capturedStones,
          board_snapshot: localMove.board,
          comment: "研究模式本地落子",
          created_at: createdAt,
        };

        setResearchSession((current) => {
          if (!current) {
            return current;
          }
          const keptMoves = current.moves.slice(0, current.viewMoveNumber);
          return {
            ...current,
            moves: [...keptMoves, move],
            viewMoveNumber: keptMoves.length + 1,
          };
        });
        setError("");
        return;
      }

      if (!game || busy || game.ended_at || game.scoring_status === "confirming") {
        return;
      }
      const canCreateClassroomVariation = game.game_mode === "classroom";
      let parentMoveId;
      if (sgfReplayAvailable) {
        const parentMove = sgfReplayMoves.at(-1);
        if (parentMove && parentMove.id == null) {
          setError("当前 SGF 导入变化还未持久化，暂不能在这个节点继续创建变化。");
          return;
        }
        parentMoveId = parentMove?.id ?? null;
      } else if (viewMoveNumber !== game.moves.length && canCreateClassroomVariation) {
        const visiblePath = game.moves.slice(0, viewMoveNumber);
        parentMoveId = visiblePath.at(-1)?.id ?? null;
      } else if (viewMoveNumber !== game.moves.length) {
        setError("请先前进到最后一步再继续落子。");
        return;
      }

      setBusy(true);
      setError("");
      try {
        const result = await playMove(game.id, x, y, currentTurnElapsedMs(), parentMoveId);
        await updateGameAndMaybePosition(result.game);
      } catch (err) {
        if (err.message === "game_not_found") {
          try {
            localStorage.removeItem(STORAGE_KEY);
            const newGame = await createGame(DEFAULT_GAME_METADATA);
            localStorage.setItem(STORAGE_KEY, newGame.id);
            resetTurnClock();
            const result = await playMove(newGame.id, x, y, currentTurnElapsedMs());
            await updateGameAndMaybePosition(result.game);
            return;
          } catch (retryErr) {
            setError(retryErr.message || "落子失败");
            return;
          }
        }
        setError(err.message || "落子失败");
      } finally {
        setBusy(false);
      }
    },
    [
      busy,
      currentTurnElapsedMs,
      game,
      resetTurnClock,
      researchSession,
      sgfReplayAvailable,
      sgfReplayMoves,
      updateGameAndMaybePosition,
      viewMoveNumber,
    ],
  );

  const handlePass = useCallback(async () => {
    if (!game || busy || game.ended_at || game.scoring_status === "confirming") {
      return;
    }
    if (viewMoveNumber !== game.moves.length) {
      setError("请先前进到最后一步再停一手。");
      return;
    }

    setBusy(true);
    setError("");
    try {
      const result = await passMove(game.id, currentTurnElapsedMs());
      await updateGameAndMaybePosition(result.game);
    } catch (err) {
      setError(err.message || "停一手失败");
    } finally {
      setBusy(false);
    }
  }, [busy, currentTurnElapsedMs, game, updateGameAndMaybePosition, viewMoveNumber]);

  const handleResign = useCallback(async () => {
    if (!game || busy || game.ended_at || game.scoring_status === "confirming") {
      return;
    }
    if (viewMoveNumber !== game.moves.length) {
      setError("请先前进到最后一步再认输。");
      return;
    }

    setBusy(true);
    setError("");
    try {
      const result = await resignGame(game.id, currentTurnElapsedMs());
      await updateGameAndMaybePosition(result.game);
    } catch (err) {
      setError(err.message || "认输失败");
    } finally {
      setBusy(false);
    }
  }, [busy, currentTurnElapsedMs, game, updateGameAndMaybePosition, viewMoveNumber]);

  const handleConfirmScore = useCallback(async () => {
    if (!game || busy || game.scoring_status !== "confirming") {
      return;
    }

    setBusy(true);
    setError("");
    try {
      const result = await confirmScore(game.id, game.scoring_confirmation_next);
      await updateGameAndMaybePosition(result.game);
    } catch (err) {
      setError(err.message || "确认计分失败");
    } finally {
      setBusy(false);
    }
  }, [busy, game, updateGameAndMaybePosition]);

  const handleDisputeScoring = useCallback(async () => {
    if (!game || busy || game.scoring_status !== "confirming") {
      return;
    }

    setBusy(true);
    setError("");
    try {
      const result = await disputeScoring(
        game.id,
        "用户不同意 AI/mock 死子标记，恢复对局。",
      );
      await updateGameAndMaybePosition(result.game);
    } catch (err) {
      setError(err.message || "恢复对局失败");
    } finally {
      setBusy(false);
    }
  }, [busy, game, updateGameAndMaybePosition]);

  const handleUndoTurn = useCallback(async () => {
    if (!game || !game.moves.length || busy) {
      return;
    }
    if (viewMoveNumber !== game.moves.length) {
      setError("请先前进到最后一步再悔棋。");
      return;
    }

    setBusy(true);
    setError("");
    try {
      const result = await undoTurn(game.id);
      await updateGameAndMaybePosition(result.game, { autoAi: false });
    } catch (err) {
      setError(err.message || "悔棋失败");
    } finally {
      setBusy(false);
    }
  }, [busy, game, updateGameAndMaybePosition, viewMoveNumber]);

  const handleClear = useCallback(async () => {
    const hasClearableBoard =
      Boolean(game?.moves?.length) || Boolean(game?.setup_stones?.length);
    if (!game || !hasClearableBoard || busy) {
      return;
    }

    setBusy(true);
    setError("");
    try {
      const result = await clearMoves(game.id);
      await updateGameAndMaybePosition(result.game, { autoAi: false });
    } catch (err) {
      setError(err.message || "清空失败");
    } finally {
      setBusy(false);
    }
  }, [busy, game, updateGameAndMaybePosition]);

  const handleNewGame = useCallback(async (metadata = {}) => {
    if (busy) {
      return;
    }

    setBusy(true);
    setError("");
    try {
      const newGame = await createGame({
        ...DEFAULT_GAME_METADATA,
        ...metadata,
      });
      localStorage.setItem(STORAGE_KEY, newGame.id);
      setPositionJudgment(null);
      setShowPosition(false);
      return await updateGameAndMaybePosition(newGame, { showPosition: false });
    } catch (err) {
      setError(err.message || "创建棋局失败");
      return null;
    } finally {
      setBusy(false);
    }
  }, [busy, updateGameAndMaybePosition]);

  const handleExportSgf = useCallback(async () => {
    if (!game || busy) {
      return null;
    }

    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await exportSgfRequest(game.id);
      const saved = await saveSgfWithPicker(
        result.filename || `go-game-${game.id}.sgf`,
        result.sgf,
      );
      if (saved.method === "picker") {
        setNotice(`SGF 已保存为 ${saved.filename}`);
      } else {
        setNotice("当前浏览器不支持保存对话框，已按下载方式导出 SGF。");
      }
      return result;
    } catch (err) {
      if (isFilePickerCanceled(err)) {
        return null;
      }
      setError(err.message || "导出 SGF 失败");
      return null;
    } finally {
      setBusy(false);
    }
  }, [busy, game]);

  const handleImportSgf = useCallback(async (file) => {
    if (busy) {
      return null;
    }

    setBusy(true);
    setError("");
    setNotice("");
    try {
      const sgfText = await file.text();
      const result = await importSgfRequest(sgfText);
      localStorage.setItem(STORAGE_KEY, result.game.id);
      setGame(result.game);
      setViewMoveNumber(0);
      setSgfReplayPath([]);
      setPositionJudgment(null);
      setAiHint(null);
      setAiThinking(null);
      setShowPosition(false);
      resetTurnClock();
      setNotice(`SGF 已导入：${file.name || "本地文件"}`);
      return result;
    } catch (err) {
      setError(err.message || "导入 SGF 失败");
      return null;
    } finally {
      setBusy(false);
    }
  }, [busy, resetTurnClock]);

  const handleSaveMoveComment = useCallback(async (moveOrId, comment, options = {}) => {
    const silent = Boolean(options.silent);
    if (!game || (!silent && busy)) {
      return null;
    }
    const moveId = typeof moveOrId === "object" ? moveOrId?.id : moveOrId;
    const sgfPath = typeof moveOrId === "object" ? moveOrId?.sgf_path : null;
    const preferredPath = Array.isArray(sgfPath) ? sgfPath : null;
    if (moveId == null && !Array.isArray(sgfPath)) {
      if (!silent) {
        setError("请选择一手棋再写讲解。");
      }
      return null;
    }

    if (!silent) {
      setBusy(true);
    }
    setError("");
    if (!silent) {
      setNotice("");
    }
    try {
      const result = moveId != null
        ? await updateMoveComment(game.id, moveId, comment)
        : await updateSgfNodeComment(game.id, sgfPath, comment);
      setGame(result.game);
      if (shouldLoadSgfTree(result.game)) {
        await loadSgfTreeForGame(result.game, { preferredPath });
      }
      if (!silent) {
        setNotice("本手讲解已保存，导出 SGF 时会写入 C[]。");
      }
      return result;
    } catch (err) {
      setError(err.message || "保存讲解失败");
      return null;
    } finally {
      if (!silent) {
        setBusy(false);
      }
    }
  }, [busy, game, loadSgfTreeForGame]);

  const turnElapsedMs = useMemo(() => {
    if (!game || game.ended_at || game.scoring_status === "confirming") {
      return 0;
    }
    return Math.max(0, clockTick - turnStartedAtRef.current);
  }, [clockTick, game]);

  const aiThinkingElapsedSeconds = useMemo(() => {
    if (!aiThinking?.startedAt) {
      return 0;
    }
    return Math.max(0, Math.floor((clockTick - aiThinking.startedAt) / 1000));
  }, [aiThinking, clockTick]);

  const positionLoadingSeconds = useMemo(() => {
    if (!positionStartedAt) {
      return 0;
    }
    return Math.max(1, Math.floor((clockTick - positionStartedAt) / 1000) + 1);
  }, [clockTick, positionStartedAt]);

  const katagoAnalysisLoadingSeconds = useMemo(() => {
    if (!katagoAnalysisStartedAt) {
      return 0;
    }
    return Math.max(1, Math.floor((clockTick - katagoAnalysisStartedAt) / 1000) + 1);
  }, [clockTick, katagoAnalysisStartedAt]);

  const singleMoveReviewLoadingSeconds = useMemo(() => {
    if (!singleMoveReviewStartedAt) {
      return 0;
    }
    return Math.max(1, Math.floor((clockTick - singleMoveReviewStartedAt) / 1000) + 1);
  }, [clockTick, singleMoveReviewStartedAt]);

  const wholeGameReviewLoadingSeconds = useMemo(() => {
    if (!wholeGameReviewStartedAt) {
      return 0;
    }
    return Math.max(1, Math.floor((clockTick - wholeGameReviewStartedAt) / 1000) + 1);
  }, [clockTick, wholeGameReviewStartedAt]);

  const handleMoveViewBy = useCallback((delta) => {
    if (researchSession) {
      setResearchSession((current) => {
        if (!current) {
          return current;
        }
        return {
          ...current,
          viewMoveNumber: Math.max(0, Math.min(current.moves.length, current.viewMoveNumber + delta)),
        };
      });
      setError("");
      return;
    }

    const moveCount = game?.moves?.length || 0;
    setViewMoveNumber((current) => Math.max(0, Math.min(moveCount, current + delta)));
    setError("");
  }, [game?.moves?.length, researchSession]);

  const handleMoveViewToStart = useCallback(() => {
    if (researchSession) {
      setResearchSession((current) => current ? { ...current, viewMoveNumber: 0 } : current);
      setError("");
      return;
    }

    setViewMoveNumber(0);
    setError("");
  }, [researchSession]);

  const handleMoveViewToEnd = useCallback(() => {
    if (researchSession) {
      setResearchSession((current) => current ? { ...current, viewMoveNumber: current.moves.length } : current);
      setError("");
      return;
    }

    setViewMoveNumber(game?.moves?.length || 0);
    setError("");
  }, [game?.moves?.length, researchSession]);

  const handleJumpToMoveNumber = useCallback((moveNumber) => {
    const parsed = Number(moveNumber);
    if (!Number.isFinite(parsed)) {
      return;
    }
    const target = Math.max(0, Math.floor(parsed));
    if (researchSession) {
      setResearchSession((current) => {
        if (!current) {
          return current;
        }
        return {
          ...current,
          viewMoveNumber: Math.max(0, Math.min(current.moves.length, target - current.baseMoves.length)),
        };
      });
      setError("");
      return;
    }

    if (sgfReplayAvailable && sgfTree?.root) {
      setSgfReplayPath((current) => {
        const boundedTarget = Math.max(0, Math.min(target, sgfReplayTotalMoves || target));
        if (boundedTarget <= current.length) {
          return current.slice(0, boundedTarget);
        }
        return movePathBy(sgfTree.root, current, boundedTarget - current.length);
      });
      setError("");
      return;
    }

    const moveCount = game?.moves?.length || 0;
    setViewMoveNumber(Math.max(0, Math.min(moveCount, target)));
    setError("");
  }, [game?.moves?.length, researchSession, sgfReplayAvailable, sgfReplayTotalMoves, sgfTree]);

  const handleSgfReplayBy = useCallback((delta) => {
    if (!sgfTree?.root) {
      return;
    }

    setSgfReplayPath((current) => movePathBy(sgfTree.root, current, delta));
    setError("");
  }, [sgfTree]);

  const handleSgfReplayToStart = useCallback(() => {
    setSgfReplayPath([]);
    setError("");
  }, []);

  const handleSgfReplayToEnd = useCallback(() => {
    if (!sgfTree?.root) {
      return;
    }

    setSgfReplayPath((current) => {
      const node = nodeAtPath(sgfTree.root, current);
      return [...current, ...firstChildPath(node)];
    });
    setError("");
  }, [sgfTree]);

  const handleSgfBranchSelect = useCallback((index) => {
    if (!sgfTree?.root) {
      return;
    }

    setSgfReplayPath((current) => {
      const node = nodeAtPath(sgfTree.root, current);
      if (!node?.children?.[index]) {
        return current;
      }
      return [...current, index];
    });
    setError("");
  }, [sgfTree]);

  const canStartResearch = useMemo(() => {
    if (!game) {
      return false;
    }
    if (researchSession) {
      return true;
    }

    const importedReplay = Boolean(game.sgf_import_summary);
    const historicalView = !sgfReplayAvailable && viewMoveNumber < (game.moves?.length || 0);
    const endedReplay = Boolean(game.ended_at);
    return importedReplay || historicalView || endedReplay || sgfReplayAvailable;
  }, [game, researchSession, sgfReplayAvailable, viewMoveNumber]);

  const handleToggleResearch = useCallback(() => {
    if (researchSession) {
      setResearchSession(null);
      setError("");
      return;
    }

    if (!game || !canStartResearch) {
      setError("研究模式只能在复盘中使用，请先导入 SGF 或回看历史手。");
      return;
    }

    const baseMoves = sgfReplayAvailable
      ? sgfReplayMoves
      : (game.moves || []).slice(0, viewMoveNumber);
    setResearchSession({
      baseMoves,
      moves: [],
      viewMoveNumber: 0,
      started_at: new Date().toISOString(),
    });
    setAiHint(null);
    setPositionJudgment(null);
    setShowPosition(false);
    setError("");
  }, [canStartResearch, game, researchSession, sgfReplayAvailable, sgfReplayMoves, viewMoveNumber]);

  const handleTogglePosition = useCallback(async () => {
    if (!game || busy) {
      return;
    }
    if (viewMoveNumber !== game.moves.length) {
      setError("形势判断需要在最后一步查看。");
      return;
    }

    setError("");
    if (showPosition) {
      setShowPosition(false);
      return;
    }

    setShowPosition(true);
    await loadPositionJudgment(game.id);
  }, [busy, game, loadPositionJudgment, showPosition, viewMoveNumber]);

  const researchVisibleMoves = useMemo(() => {
    if (!researchSession) {
      return [];
    }
    return [
      ...researchSession.baseMoves,
      ...researchSession.moves.slice(0, researchSession.viewMoveNumber),
    ];
  }, [researchSession]);

  return useMemo(
    () => ({
      aiHint,
      aiThinking,
      aiThinkingElapsedSeconds,
      busy,
      error,
      exportSgf: handleExportSgf,
      game,
      importSgf: handleImportSgf,
      katagoAnalysis,
      katagoAnalysisLoading,
      katagoAnalysisLoadingSeconds,
      loading,
      moveViewBy: handleMoveViewBy,
      moveViewToEnd: handleMoveViewToEnd,
      moveViewToStart: handleMoveViewToStart,
      jumpToMoveNumber: handleJumpToMoveNumber,
      positionJudgment,
      positionLoading,
      positionLoadingSeconds,
      canStartResearch,
      researchMode: Boolean(researchSession),
      researchBaseMoveCount: researchSession?.baseMoves.length || 0,
      researchMoveCount: researchSession?.moves.length || 0,
      researchViewMoveNumber: researchSession?.viewMoveNumber || 0,
      researchVisibleMoves,
      requestAiHint: handleAiHint,
      requestKataGoAnalysis: handleKataGoAnalysis,
      requestSingleMoveReview: handleSingleMoveReview,
      requestWholeGameReview: handleWholeGameReview,
      saveMoveComment: handleSaveMoveComment,
      selectSgfBranch: handleSgfBranchSelect,
      showPosition,
      singleMoveReview,
      singleMoveReviewLoading,
      singleMoveReviewLoadingSeconds,
      wholeGameReview,
      wholeGameReviewLoading,
      wholeGameReviewLoadingSeconds,
      notice,
      clear: handleClear,
      confirmScore: handleConfirmScore,
      disputeScoring: handleDisputeScoring,
      newGame: handleNewGame,
      pass: handlePass,
      play: handlePlay,
      reload: ensureGame,
      resign: handleResign,
      sgfReplayAvailable,
      sgfReplayBranches,
      sgfReplayBy: handleSgfReplayBy,
      sgfReplayMainlinePath,
      sgfReplayMoves,
      sgfReplayNode,
      sgfReplayPath,
      sgfReplayToEnd: handleSgfReplayToEnd,
      sgfReplayToStart: handleSgfReplayToStart,
      sgfReplayTotalMoves,
      togglePosition: handleTogglePosition,
      toggleResearch: handleToggleResearch,
      turnElapsedMs,
      undoTurn: handleUndoTurn,
      viewMoveNumber,
    }),
    [
      aiHint,
      aiThinking,
      aiThinkingElapsedSeconds,
      busy,
      ensureGame,
      error,
      game,
      handleClear,
      handleConfirmScore,
      handleDisputeScoring,
      handleExportSgf,
      handleAiHint,
      handleImportSgf,
      handleKataGoAnalysis,
      handleSingleMoveReview,
      handleWholeGameReview,
      handleMoveViewBy,
      handleMoveViewToEnd,
      handleMoveViewToStart,
      handleJumpToMoveNumber,
      handleNewGame,
      handlePass,
      handlePlay,
      handleResign,
      handleSaveMoveComment,
      handleSgfBranchSelect,
      handleSgfReplayBy,
      handleSgfReplayToEnd,
      handleSgfReplayToStart,
      handleTogglePosition,
      handleToggleResearch,
      handleUndoTurn,
      loading,
      notice,
      katagoAnalysis,
      katagoAnalysisLoading,
      katagoAnalysisLoadingSeconds,
      positionJudgment,
      positionLoading,
      positionLoadingSeconds,
      canStartResearch,
      researchSession,
      researchVisibleMoves,
      sgfReplayAvailable,
      sgfReplayBranches,
      sgfReplayMainlinePath,
      sgfReplayMoves,
      sgfReplayNode,
      sgfReplayPath,
      sgfReplayTotalMoves,
      showPosition,
      singleMoveReview,
      singleMoveReviewLoading,
      singleMoveReviewLoadingSeconds,
      wholeGameReview,
      wholeGameReviewLoading,
      wholeGameReviewLoadingSeconds,
      turnElapsedMs,
      viewMoveNumber,
    ],
  );
}
