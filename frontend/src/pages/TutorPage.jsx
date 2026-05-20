import { useEffect, useRef, useState } from "react";
import GoBoard from "../components/GoBoard.jsx";
import {
  boardFromMoves,
  boardStoneCounts,
  colorLabel,
  coordinate,
  movePointLabel,
  nextColorForGame,
  playLocalMove,
} from "../lib/go.js";

const TIME_CONTROL_OPTIONS = [
  ["none", "不计时", { system: "none" }],
  [
    "fast_10m_3x30s",
    "快速对局 10分+3*30秒",
    { system: "byoyomi", main_time_ms: 600_000, byoyomi_period_ms: 30_000, byoyomi_periods: 3 },
  ],
  [
    "standard_20m_3x30s",
    "标准对局 20分+3*30秒",
    { system: "byoyomi", main_time_ms: 1_200_000, byoyomi_period_ms: 30_000, byoyomi_periods: 3 },
  ],
  [
    "match_60m_5x30s",
    "标准比赛 60分+5*30秒",
    { system: "byoyomi", main_time_ms: 3_600_000, byoyomi_period_ms: 30_000, byoyomi_periods: 5 },
  ],
];

const PROBLEM_SEVERITY_FILTERS = [
  ["all", "全部"],
  ["blunder", "严重"],
  ["mistake", "问题"],
  ["inaccuracy", "缓手"],
  ["question", "疑问"],
];

const REVIEW_TRAINING_ENABLED = false;

function emptyBatchReviewState() {
  return {
    active: false,
    completed: 0,
    currentMoveNumber: null,
    failed: 0,
    message: "",
    statusByMove: {},
    total: 0,
  };
}

function emptyReviewTrainingState() {
  return {
    active: false,
    attempt: null,
    error: "",
    problem: null,
  };
}

function pointFromCoord(coord) {
  const match = String(coord || "").toUpperCase().match(/^([A-HJ-T])([1-9]|1[0-9])$/);
  if (!match) {
    return null;
  }
  const x = "ABCDEFGHJKLMNOPQRST".indexOf(match[1]);
  const row = Number(match[2]);
  if (x < 0 || row < 1 || row > 19) {
    return null;
  }
  return { x, y: 19 - row };
}

function displayCoord(coord) {
  const value = String(coord || "").toUpperCase();
  const match = value.match(/^([A-HJ-T])([1-9]|1[0-9])$/);
  if (!match) {
    return coord || "-";
  }
  const row = Number(match[2]);
  if (row < 1 || row > 19) {
    return value;
  }
  return value;
}

function displayCoordText(text) {
  return text || "";
}

function displayMovePointLabel(move) {
  const label = movePointLabel(move);
  return displayCoord(label);
}

function oppositeColor(color) {
  return color === "black" ? "white" : "black";
}

function variationMarkersFromPv(pv, firstColor, rankOffset = 0) {
  if (!Array.isArray(pv)) {
    return [];
  }
  const occupied = new Set();
  let color = firstColor === "white" ? "white" : "black";
  const markers = [];
  pv.slice(0, 12).forEach((coord) => {
    const point = pointFromCoord(coord);
    if (point) {
      const key = `${point.x}-${point.y}`;
      if (!occupied.has(key)) {
        occupied.add(key);
        markers.push({
          ...point,
          color,
          coord,
          rank: rankOffset + markers.length + 1,
        });
      }
    }
    color = oppositeColor(color);
  });
  return markers;
}

function colorAfterMoves(color, moveCount) {
  const baseColor = color === "white" ? "white" : "black";
  return moveCount % 2 === 0 ? baseColor : oppositeColor(baseColor);
}

function variationReplayMovesFromPv({
  baseMoveNumber = 0,
  baseMoves = [],
  firstColor,
  pv = [],
  setupStones = [],
  step = 0,
}) {
  const replayMoves = [];
  let board = boardFromMoves(baseMoves, setupStones);
  let color = firstColor === "white" ? "white" : "black";
  const maxStep = Math.max(0, Math.min(Number(step) || 0, pv.length));

  for (let index = 0; index < maxStep; index += 1) {
    const coord = String(pv[index] || "").toUpperCase();
    const point = pointFromCoord(coord);
    if (!point) {
      break;
    }

    const result = playLocalMove(board, point.x, point.y, color);
    if (!result.ok) {
      break;
    }

    replayMoves.push({
      captured_stones: result.capturedStones || [],
      color,
      coord,
      is_variation: true,
      number: baseMoveNumber + index + 1,
      variation_number: index + 1,
      x: point.x,
      y: point.y,
    });
    board = result.board;
    color = oppositeColor(color);
  }

  return replayMoves;
}

export default function TutorPage({ controller }) {
  const [showNewGameDialog, setShowNewGameDialog] = useState(false);
  const [newGameSide, setNewGameSide] = useState("black");
  const [newGameTimePreset, setNewGameTimePreset] = useState("none");
  const [newGameMode, setNewGameMode] = useState("classroom");
  const sgfFileInputRef = useRef(null);
  const wholeGameReviewMovesRef = useRef([]);
  const {
    aiThinking,
    aiThinkingElapsedSeconds,
    busy,
    clear,
    confirmScore,
    disputeScoring,
    error,
    exportSgf,
    game,
    importSgf,
    jumpToMoveNumber,
    katagoAnalysis,
    katagoAnalysisLoading,
    katagoAnalysisLoadingSeconds,
    loading,
    moveViewBy,
    moveViewToEnd,
    moveViewToStart,
    newGame,
    notice,
    pass,
    play,
    positionJudgment,
    positionLoading,
    positionLoadingSeconds,
    canStartResearch,
    researchBaseMoveCount,
    researchMode,
    researchMoveCount,
    researchViewMoveNumber,
    researchVisibleMoves,
    requestAiHint,
    requestKataGoAnalysis,
    requestSingleMoveReview,
    requestWholeGameReview,
    resign,
    saveMoveComment,
    selectSgfBranch,
    showPosition,
    singleMoveReviewLoading,
    singleMoveReviewLoadingSeconds,
    wholeGameReview,
    wholeGameReviewLoading,
    wholeGameReviewLoadingSeconds,
    sgfReplayAvailable,
    sgfReplayBranches,
    sgfReplayBy,
    sgfReplayMoves,
    sgfReplayPath,
    sgfReplayToEnd,
    sgfReplayToStart,
    sgfReplayTotalMoves,
    togglePosition,
    toggleResearch,
    turnElapsedMs,
    undoTurn,
    viewMoveNumber,
  } = controller;

  const persistedMoves = game?.moves || [];
  const isSgfReplay = !researchMode && Boolean(sgfReplayAvailable);
  const moves = researchMode ? researchVisibleMoves : isSgfReplay ? sgfReplayMoves : persistedMoves;
  const visibleMoveNumber = researchMode
    ? researchBaseMoveCount + researchViewMoveNumber
    : isSgfReplay
      ? moves.length
      : Math.min(viewMoveNumber, moves.length);
  const visibleMoves = researchMode ? moves : isSgfReplay ? moves : moves.slice(0, visibleMoveNumber);
  const commentMoveKeyFor = (move) => {
    if (!move || move.is_research) {
      return null;
    }
    if (move.id != null) {
      return `move-${move.id}`;
    }
    if (Array.isArray(move.sgf_path)) {
      return `sgf-${move.sgf_path.join("-")}`;
    }
    return null;
  };
  const editableCommentMoves = visibleMoves.filter((move) => commentMoveKeyFor(move));
  const editableCommentMoveKey = editableCommentMoves
    .map((move) => `${commentMoveKeyFor(move)}:${move.comment || ""}`)
    .join("|");
  const [selectedMoveKey, setSelectedMoveKey] = useState(null);
  const [commentDraft, setCommentDraft] = useState("");
  const [problemReviewingMoveNumber, setProblemReviewingMoveNumber] = useState(null);
  const [selectedProblemMoveNumbers, setSelectedProblemMoveNumbers] = useState(() => new Set());
  const [selectedProblemMoveNumber, setSelectedProblemMoveNumber] = useState(null);
  const [problemColorFilter, setProblemColorFilter] = useState("black");
  const [problemSeverityFilter, setProblemSeverityFilter] = useState("all");
  const [variationPreview, setVariationPreview] = useState(null);
  const [reviewTraining, setReviewTraining] = useState(emptyReviewTrainingState);
  const [batchReviewState, setBatchReviewState] = useState(emptyBatchReviewState);
  const selectedCommentMove =
    editableCommentMoves.find((move) => commentMoveKeyFor(move) === selectedMoveKey) ||
    editableCommentMoves.at(-1) ||
    null;
  const selectedCommentMoveIndex = selectedCommentMove
    ? visibleMoves.findIndex((move) => commentMoveKeyFor(move) === commentMoveKeyFor(selectedCommentMove))
    : -1;
  const totalMoveCount = researchMode
    ? researchBaseMoveCount + researchMoveCount
    : isSgfReplay
      ? sgfReplayTotalMoves || moves.length
      : moves.length;
  const isViewingLatest = researchMode
    ? researchViewMoveNumber === researchMoveCount
    : !isSgfReplay && visibleMoveNumber === moves.length;
  const canReplayBack = researchMode
    ? researchViewMoveNumber > 0
    : isSgfReplay
      ? sgfReplayPath.length > 0
      : visibleMoveNumber > 0;
  const canReplayForward = researchMode
    ? researchViewMoveNumber < researchMoveCount
    : isSgfReplay
      ? sgfReplayBranches.length > 0
      : visibleMoveNumber < moves.length;
  const setupStones = game?.setup_stones || [];
  const hasClearableBoard = persistedMoves.length > 0 || setupStones.length > 0;
  const currentKataGoAnalysis = katagoAnalysis?.analyses?.[0] || null;
  const canRequestKataGoAnalysis = Boolean(game) && !loading && !katagoAnalysisLoading;
  const canRequestSingleMoveReview = Boolean(selectedCommentMove) && !busy && !loading && !singleMoveReviewLoading && !researchMode && !batchReviewState.active;
  const canRequestWholeGameReview = Boolean(game) && visibleMoves.length > 0 && !busy && !loading && !wholeGameReviewLoading && !researchMode && !batchReviewState.active;
  const nextColor = researchMode
    ? nextColorForGame(visibleMoves, game?.handicap_count || 0)
    : isViewingLatest
      ? game?.next_color || "black"
      : nextColorForGame(visibleMoves, game?.handicap_count || 0);
  const recommendationMarkers =
    currentKataGoAnalysis?.turn === visibleMoves.length
      ? (currentKataGoAnalysis.recommendations || [])
        .slice(0, 5)
        .map((item, index) => {
          const point = pointFromCoord(item.move || item.coord);
          if (!point) {
            return null;
          }
          return {
            ...point,
            coord: item.move || item.coord,
            color: currentKataGoAnalysis.next_color || nextColor,
            rank: index + 1,
          };
        })
        .filter(Boolean)
      : [];
  const gameMode = game?.game_mode || "classroom";
  const isAiTutor = gameMode === "ai_tutor";
  const isAiTurn =
    isViewingLatest &&
    (gameMode === "ai_game" || gameMode === "ai_tutor") &&
    nextColor !== (game?.player_color || "black") &&
    !game?.ended_at &&
    game?.scoring_status !== "confirming";
  const reviewTrainingActive = REVIEW_TRAINING_ENABLED && Boolean(reviewTraining.active && reviewTraining.problem);
  const reviewTrainingSourceMoves = wholeGameReviewMovesRef.current.length > 0
    ? wholeGameReviewMovesRef.current
    : moves;
  const reviewTrainingBaseMoves = reviewTrainingActive
    ? reviewTrainingSourceMoves.slice(0, Math.max(0, reviewTraining.problem.move_number - 1))
    : [];
  const variationReplayActive = !reviewTrainingActive && Boolean(variationPreview?.pv?.length);
  const variationReplaySourceMoves = wholeGameReviewMovesRef.current.length > 0
    ? wholeGameReviewMovesRef.current
    : moves;
  const variationReplayBaseMoves = variationReplayActive
    ? variationReplaySourceMoves.slice(0, Math.max(0, variationPreview.baseMoveNumber || 0))
    : [];
  const variationReplayMoves = variationReplayActive
    ? variationReplayMovesFromPv({
      baseMoveNumber: variationPreview.baseMoveNumber || 0,
      baseMoves: variationReplayBaseMoves,
      firstColor: variationPreview.firstColor,
      pv: variationPreview.pv,
      setupStones,
      step: variationPreview.currentStep,
    })
    : [];
  const variationReplayStep = variationReplayMoves.length;
  const variationReplayTotal = variationPreview?.pv?.length || 0;
  const temporaryBoardActive = reviewTrainingActive || variationReplayActive;
  const boardMoves = reviewTrainingActive
    ? [
      ...reviewTrainingBaseMoves,
      ...(reviewTraining.attempt?.move ? [reviewTraining.attempt.move] : []),
    ]
    : variationReplayActive
      ? [...variationReplayBaseMoves, ...variationReplayMoves]
    : visibleMoves;
  const boardNextColor = reviewTrainingActive
    ? reviewTraining.problem.color
    : variationReplayActive
      ? colorAfterMoves(variationPreview.firstColor, variationReplayStep)
    : nextColor;
  const trainingMarkers = reviewTrainingActive ? reviewTrainingMarkersFor(reviewTraining) : [];
  const { black: blackCount, white: whiteCount } = boardStoneCounts(
    boardFromMoves(boardMoves, setupStones),
  );
  const gameEnded = !researchMode && Boolean(game?.ended_at) && isViewingLatest;
  const isScoringConfirmation = !researchMode && game?.scoring_status === "confirming" && isViewingLatest;
  const boardDisabled = reviewTrainingActive
    ? busy || loading || !game || Boolean(reviewTraining.attempt)
    : variationReplayActive
      ? true
    : researchMode
      ? busy || loading || !game
      : busy || loading || !game || gameEnded || isScoringConfirmation || isAiTurn || (!isViewingLatest && gameMode !== "classroom");
  const deadStoneCount = game?.dead_stones?.length || 0;
  const scoringConfirmations = game?.scoring_confirmations || [];
  const confirmedScoringColors = new Set(scoringConfirmations.map((item) => item.color));
  const pendingScoringColor = game?.scoring_confirmation_next;
  const finalScoreLines = finalScoreLinesFor(
    game,
    positionJudgment,
    isViewingLatest,
    visibleMoveNumber,
    totalMoveCount,
  );
  const territoryMarkers = !researchMode && showPosition && isViewingLatest ? ownershipMarkersFor(positionJudgment) : [];
  const timeControl = game?.time_control || { system: "none" };
  const timeState = game?.time_state || {};
  const selectedProblem =
    (wholeGameReview?.problems || []).find((problem) => problem.move_number === selectedProblemMoveNumber) || null;
  const variationPreviewMarkers = variationReplayActive
    ? variationMarkersFromPv(
      (variationPreview.pv || []).slice(variationReplayStep),
      boardNextColor,
      variationReplayStep,
    )
    : variationPreview?.markers || [];
  const handleSgfFileChange = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) {
      return;
    }
    await importSgf(file);
  };
  const handleSelectCommentMove = (move) => {
    const key = commentMoveKeyFor(move);
    if (!key) {
      return;
    }
    setSelectedMoveKey(key);
    setCommentDraft(move.comment || "");
  };
  const handleSaveComment = async () => {
    if (!selectedCommentMove) {
      return;
    }
    const result = await saveMoveComment(selectedCommentMove, commentDraft);
    if (result) {
      setCommentDraft(result.move_comment?.comment || "");
    }
  };
  const aiReviewText = (commentary) => `AI讲解：${commentary}`;
  const appendAiReviewText = (baseText, commentary) => {
    const trimmed = String(baseText || "").trim();
    const nextText = aiReviewText(commentary);
    return trimmed ? `${trimmed}\n\n${nextText}` : nextText;
  };
  const movesForProblemReview = () => (
    wholeGameReviewMovesRef.current.length > 0 ? wholeGameReviewMovesRef.current : moves
  );
  const problemMatchesFilters = (problem, color = problemColorFilter, severity = problemSeverityFilter) => (
    problem?.color === color && (severity === "all" || problem?.severity === severity)
  );
  const filteredProblemsFor = (color = problemColorFilter, severity = problemSeverityFilter) => (
    (wholeGameReview?.problems || []).filter((problem) => problemMatchesFilters(problem, color, severity))
  );
  const handleAiMoveReview = async () => {
    if (!selectedCommentMove || selectedCommentMoveIndex < 0) {
      return;
    }
    const result = await requestSingleMoveReview(visibleMoves, selectedCommentMoveIndex);
    const commentary = result?.review?.commentary?.trim();
    if (!commentary) {
      return;
    }
    setCommentDraft((current) => {
      const trimmed = current.trim();
      const nextText = aiReviewText(commentary);
      return trimmed ? `${trimmed}\n\n${nextText}` : nextText;
    });
  };
  const handleProblemAiReview = async (problem) => {
    if (problemReviewingMoveNumber !== null || batchReviewState.active) {
      return;
    }
    const reviewMoves = movesForProblemReview();
    const moveIndex = reviewMoves.findIndex((item, index) => (item.number || index + 1) === problem.move_number);
    const move = reviewMoves[moveIndex];
    if (!move) {
      return;
    }
    const key = commentMoveKeyFor(move);
    if (key) {
      setSelectedMoveKey(key);
    }
    setProblemReviewingMoveNumber(problem.move_number);
    try {
      const result = await requestSingleMoveReview(reviewMoves, moveIndex);
      const commentary = result?.review?.commentary?.trim();
      if (!commentary) {
        return;
      }
      setCommentDraft((current) => {
        const currentBelongsToMove = key && selectedMoveKey === key;
        const baseText = (currentBelongsToMove ? current : move.comment || "").trim();
        return appendAiReviewText(baseText, commentary);
      });
    } finally {
      setProblemReviewingMoveNumber(null);
    }
  };
  const jumpAndSelectProblemMove = (problem) => {
    if (!problem?.move_number) {
      return;
    }
    setVariationPreview(null);
    setReviewTraining(emptyReviewTrainingState());
    setSelectedProblemMoveNumber(problem.move_number);
    jumpToMoveNumber?.(problem.move_number);
    const move = movesForProblemReview().find((item, index) => (item.number || index + 1) === problem.move_number);
    if (move) {
      handleSelectCommentMove(move);
    }
  };
  const handleProblemColorChange = (color) => {
    const nextColor = color === "white" ? "white" : "black";
    setProblemColorFilter(nextColor);
    setSelectedProblemMoveNumbers(new Set());
    setVariationPreview(null);
    setReviewTraining(emptyReviewTrainingState());
    const currentProblem = (wholeGameReview?.problems || []).find(
      (problem) => problem.move_number === selectedProblemMoveNumber,
    );
    if (problemMatchesFilters(currentProblem, nextColor, problemSeverityFilter)) {
      return;
    }
    const firstProblem = filteredProblemsFor(nextColor, problemSeverityFilter)[0];
    if (firstProblem) {
      jumpAndSelectProblemMove(firstProblem);
    } else {
      setSelectedProblemMoveNumber(null);
    }
  };
  const handleProblemSeverityChange = (severity) => {
    const nextSeverity = PROBLEM_SEVERITY_FILTERS.some(([value]) => value === severity) ? severity : "all";
    setProblemSeverityFilter(nextSeverity);
    setSelectedProblemMoveNumbers(new Set());
    setVariationPreview(null);
    setReviewTraining(emptyReviewTrainingState());
    const currentProblem = (wholeGameReview?.problems || []).find(
      (problem) => problem.move_number === selectedProblemMoveNumber,
    );
    if (problemMatchesFilters(currentProblem, problemColorFilter, nextSeverity)) {
      return;
    }
    const firstProblem = filteredProblemsFor(problemColorFilter, nextSeverity)[0];
    if (firstProblem) {
      jumpAndSelectProblemMove(firstProblem);
    } else {
      setSelectedProblemMoveNumber(null);
    }
  };
  const handleShowProblemVariation = (problem) => {
    const pv = (problem?.best_pv || []).filter((coord) => pointFromCoord(coord));
    if (!problem?.move_number || pv.length === 0) {
      return;
    }
    setReviewTraining(emptyReviewTrainingState());
    setSelectedProblemMoveNumber(problem.move_number);
    jumpToMoveNumber?.(Math.max(0, problem.move_number - 1));
    setVariationPreview({
      baseMoveNumber: Math.max(0, problem.move_number - 1),
      currentStep: 0,
      firstColor: problem.color,
      markers: variationMarkersFromPv(pv, problem.color),
      problemMoveNumber: problem.move_number,
      pv,
    });
  };
  const handleVariationReplayBy = (delta) => {
    setVariationPreview((current) => {
      if (!current?.pv?.length) {
        return current;
      }
      return {
        ...current,
        currentStep: clampNumber((current.currentStep || 0) + delta, 0, current.pv.length),
      };
    });
  };
  const handleVariationReplayToStart = () => {
    setVariationPreview((current) => (
      current?.pv?.length ? { ...current, currentStep: 0 } : current
    ));
  };
  const handleVariationReplayToEnd = () => {
    setVariationPreview((current) => (
      current?.pv?.length ? { ...current, currentStep: current.pv.length } : current
    ));
  };
  const handleClearVariationPreview = () => {
    setVariationPreview(null);
  };
  const handleReturnToProblemMove = (problem) => {
    if (!problem?.move_number) {
      return;
    }
    setVariationPreview(null);
    setReviewTraining(emptyReviewTrainingState());
    jumpToMoveNumber?.(problem.move_number);
    const move = movesForProblemReview().find((item, index) => (item.number || index + 1) === problem.move_number);
    if (move) {
      handleSelectCommentMove(move);
    }
  };
  const handleStartReviewTraining = (problem) => {
    if (!problem?.move_number || !problem?.color) {
      return;
    }
    setVariationPreview(null);
    setSelectedProblemMoveNumber(problem.move_number);
    if (problem.color === "black" || problem.color === "white") {
      setProblemColorFilter(problem.color);
    }
    setReviewTraining({
      active: true,
      attempt: null,
      error: "",
      problem,
    });
    jumpToMoveNumber?.(Math.max(0, problem.move_number - 1));
  };
  const handleResetReviewTraining = () => {
    const problem = reviewTraining.problem;
    if (reviewTraining.active && problem?.move_number) {
      jumpToMoveNumber?.(Math.max(0, problem.move_number - 1));
    }
    setReviewTraining((current) => (
      current.active && current.problem ? { ...current, attempt: null, error: "" } : current
    ));
  };
  const handleExitReviewTraining = () => {
    const problem = reviewTraining.problem;
    setReviewTraining(emptyReviewTrainingState());
    if (problem?.move_number) {
      jumpAndSelectProblemMove(problem);
    }
  };
  const handleTrainingPlay = (x, y) => {
    setReviewTraining((current) => {
      const problem = current.problem;
      if (!current.active || !problem || current.attempt) {
        return current;
      }
      const reviewMoves = movesForProblemReview();
      const baseMoves = reviewMoves.slice(0, Math.max(0, problem.move_number - 1));
      const board = boardFromMoves(baseMoves, setupStones);
      const result = playLocalMove(board, x, y, problem.color);
      if (!result.ok) {
        return { ...current, error: result.error || "该点不能落子。" };
      }

      const coord = coordinate(x, y);
      const actualMove = problem.actual_move || problem.coord;
      const bestMove = problem.best_move;
      const move = {
        captured_stones: result.capturedStones || [],
        color: problem.color,
        coord,
        is_training: true,
        number: problem.move_number,
        x,
        y,
      };
      const outcome = coord === bestMove ? "best" : coord === actualMove ? "actual" : "other";
      return {
        ...current,
        attempt: { coord, move, outcome, x, y },
        error: "",
      };
    });
  };
  const handleBoardPlay = async (x, y) => {
    if (reviewTrainingActive) {
      handleTrainingPlay(x, y);
      return;
    }
    setVariationPreview(null);
    await play(x, y);
  };
  const handleProblemSelectionChange = (problem) => {
    const moveNumber = problem?.move_number;
    if (!moveNumber) {
      return;
    }
    setSelectedProblemMoveNumbers((current) => {
      const next = new Set(current);
      if (next.has(moveNumber)) {
        next.delete(moveNumber);
      } else {
        next.add(moveNumber);
      }
      return next;
    });
    jumpAndSelectProblemMove(problem);
  };
  const handleToggleAllProblemSelection = () => {
    const problems = filteredProblemsFor();
    setSelectedProblemMoveNumbers((current) => {
      const selectable = problems.map((problem) => problem.move_number);
      const allSelected = selectable.length > 0 && selectable.every((moveNumber) => current.has(moveNumber));
      const next = new Set(current);
      if (allSelected) {
        selectable.forEach((moveNumber) => next.delete(moveNumber));
      } else {
        selectable.forEach((moveNumber) => next.add(moveNumber));
      }
      return next;
    });
  };
  const handleBatchProblemAiReview = async () => {
    if (batchReviewState.active || problemReviewingMoveNumber !== null) {
      return;
    }
    const problems = filteredProblemsFor()
      .filter((problem) => selectedProblemMoveNumbers.has(problem.move_number));
    if (problems.length === 0) {
      return;
    }

    const initialStatus = Object.fromEntries(problems.map((problem) => [problem.move_number, "queued"]));
    setBatchReviewState({
      active: true,
      completed: 0,
      currentMoveNumber: null,
      failed: 0,
      message: "",
      statusByMove: initialStatus,
      total: problems.length,
    });

    let completed = 0;
    let failed = 0;
    for (const problem of problems) {
      const moveNumber = problem.move_number;
      setProblemReviewingMoveNumber(moveNumber);
      setBatchReviewState((current) => ({
        ...current,
        currentMoveNumber: moveNumber,
        statusByMove: { ...current.statusByMove, [moveNumber]: "running" },
      }));

      const reviewMoves = movesForProblemReview();
      const moveIndex = reviewMoves.findIndex((item, index) => (item.number || index + 1) === moveNumber);
      const move = reviewMoves[moveIndex];
      const key = commentMoveKeyFor(move);
      try {
        if (!move || !key) {
          throw new Error("没有找到可保存讲解的目标手。");
        }
        const result = await requestSingleMoveReview(reviewMoves, moveIndex);
        const commentary = result?.review?.commentary?.trim();
        if (!commentary) {
          throw new Error("AI 没有返回讲解内容。");
        }

        const baseText = selectedMoveKey === key ? commentDraft : move.comment || "";
        const nextText = appendAiReviewText(baseText, commentary);
        const saved = await saveMoveComment(move, nextText, { silent: true });
        if (!saved) {
          throw new Error("保存讲解失败。");
        }
        if (selectedMoveKey === key) {
          setCommentDraft(saved.move_comment?.comment || nextText);
        }
        completed += 1;
        setBatchReviewState((current) => ({
          ...current,
          completed,
          statusByMove: { ...current.statusByMove, [moveNumber]: "done" },
        }));
      } catch (err) {
        failed += 1;
        setBatchReviewState((current) => ({
          ...current,
          failed,
          statusByMove: { ...current.statusByMove, [moveNumber]: "error" },
        }));
      }
    }

    setProblemReviewingMoveNumber(null);
    setBatchReviewState((current) => ({
      ...current,
      active: false,
      completed,
      currentMoveNumber: null,
      failed,
      message: `批量讲解完成：成功 ${completed} 手，失败 ${failed} 手。`,
    }));
  };
  const handleWholeGameReview = async () => {
    setVariationPreview(null);
    setReviewTraining(emptyReviewTrainingState());
    wholeGameReviewMovesRef.current = [...visibleMoves];
    await requestWholeGameReview(visibleMoves);
  };
  const handleSelectProblemMove = (problem) => {
    jumpAndSelectProblemMove(problem);
  };
  const handleSelectCurveMove = (moment) => {
    setVariationPreview(null);
    setReviewTraining(emptyReviewTrainingState());
    if (moment?.move_number) {
      jumpToMoveNumber?.(moment.move_number);
      setSelectedProblemMoveNumber(moment.move_number);
      if (moment.color === "black" || moment.color === "white") {
        setProblemColorFilter(moment.color);
        setProblemSeverityFilter("all");
      }
    }
    const move = movesForProblemReview().find((item, index) => (item.number || index + 1) === moment.move_number);
    if (move) {
      handleSelectCommentMove(move);
    }
  };

  useEffect(() => {
    if (!selectedCommentMove) {
      setSelectedMoveKey(null);
      setCommentDraft("");
      return;
    }
    const key = commentMoveKeyFor(selectedCommentMove);
    if (key !== selectedMoveKey) {
      setSelectedMoveKey(key);
    }
    setCommentDraft(selectedCommentMove.comment || "");
  }, [editableCommentMoveKey, selectedCommentMove, selectedMoveKey]);

  useEffect(() => {
    wholeGameReviewMovesRef.current = [];
  }, [game?.id]);

  const problemSignature = (wholeGameReview?.problems || [])
    .map((problem) => `${problem.move_number}:${problem.coord}`)
    .join("|");
  useEffect(() => {
    setSelectedProblemMoveNumbers(new Set());
    setVariationPreview(null);
    setReviewTraining(emptyReviewTrainingState());
    setBatchReviewState(emptyBatchReviewState());
    const problems = wholeGameReview?.problems || [];
    setSelectedProblemMoveNumber((current) => {
      if (problems.some((problem) => problem.move_number === current && problemMatchesFilters(problem))) {
        return current;
      }
      const preferred = problems.find((problem) => problemMatchesFilters(problem));
      return preferred?.move_number || null;
    });
    setProblemColorFilter((current) => {
      if (problems.length === 0) {
        return current;
      }
      if (problems.some((problem) => problem.color === current)) {
        return current;
      }
      return problems.some((problem) => problem.color === "black") ? "black" : "white";
    });
  }, [problemSignature]);

  return (
    <main className="mx-auto grid max-w-[1760px] items-start gap-5 px-4 py-5 sm:px-6 lg:grid-cols-[300px_minmax(0,1fr)_340px] xl:grid-cols-[340px_minmax(0,1fr)_360px]">
      <aside className="grid content-start gap-4">
        <section className="rounded-lg border border-black/10 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-lg font-black">AI推荐</h2>
            <span className="rounded-full bg-jade/10 px-2.5 py-1 text-xs font-black text-jade">
              KataGo
            </span>
          </div>
          <button
            className="mt-3 w-full rounded-md bg-slate-900 px-4 py-3 text-sm font-black text-white transition hover:bg-slate-800 disabled:opacity-45"
            disabled={!canRequestKataGoAnalysis}
            onClick={() => requestKataGoAnalysis(visibleMoves)}
            type="button"
          >
            {katagoAnalysisLoading ? `AI推荐分析中(${katagoAnalysisLoadingSeconds}s)` : "AI推荐"}
          </button>
          <AiRecommendationPanel analysis={currentKataGoAnalysis} loading={katagoAnalysisLoading} />
        </section>

        <section className="rounded-lg border border-black/10 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-lg font-black">整盘复盘</h2>
            <span className="rounded-full bg-jade/10 px-2.5 py-1 text-xs font-black text-jade">
              KataGo
            </span>
          </div>
          <button
            className="mt-3 w-full rounded-md bg-slate-900 px-4 py-3 text-sm font-black text-white transition hover:bg-slate-800 disabled:opacity-45"
            disabled={!canRequestWholeGameReview}
            onClick={handleWholeGameReview}
            type="button"
          >
            {wholeGameReviewLoading ? `整盘复盘中(${wholeGameReviewLoadingSeconds}s)` : "整盘复盘"}
          </button>
          <WholeGameReviewPanel
            batchReviewState={batchReviewState}
            loading={wholeGameReviewLoading}
            onBatchProblemReview={handleBatchProblemAiReview}
            onProblemClick={handleSelectProblemMove}
            onProblemColorChange={handleProblemColorChange}
            onProblemReview={handleProblemAiReview}
            onProblemSelectionChange={handleProblemSelectionChange}
            onProblemSeverityChange={handleProblemSeverityChange}
            onToggleAllProblemSelection={handleToggleAllProblemSelection}
            problemColor={problemColorFilter}
            problemSeverity={problemSeverityFilter}
            reviewingMoveNumber={problemReviewingMoveNumber}
            review={wholeGameReview}
            selectedMoveNumbers={selectedProblemMoveNumbers}
            selectedProblemMoveNumber={selectedProblemMoveNumber}
          />
        </section>

        {wholeGameReview && (
          <ProblemMoveDiagnosisPanel
            curve={wholeGameReview.winrate_curve}
            onClearVariation={handleClearVariationPreview}
            onReturnToProblem={handleReturnToProblemMove}
            onShowVariation={handleShowProblemVariation}
            onVariationReplayBy={handleVariationReplayBy}
            onVariationReplayToEnd={handleVariationReplayToEnd}
            onVariationReplayToStart={handleVariationReplayToStart}
            onExitTraining={handleExitReviewTraining}
            onResetTraining={handleResetReviewTraining}
            onStartTraining={handleStartReviewTraining}
            problem={selectedProblem}
            previewActive={variationPreview?.problemMoveNumber === selectedProblem?.move_number}
            trainingState={reviewTraining}
            variationReplayStep={variationReplayStep}
            variationReplayTotal={variationReplayTotal}
          />
        )}

        {wholeGameReview?.winrate_curve && (
          <section className="rounded-lg border border-black/10 bg-white p-4 shadow-sm">
            <div className="flex items-center justify-between gap-3">
              <h2 className="text-lg font-black">胜率曲线</h2>
              <span className="rounded-full bg-jade/10 px-2.5 py-1 text-xs font-black text-jade">
                KataGo
              </span>
            </div>
            <WinrateCurvePanel
              curve={wholeGameReview.winrate_curve}
              perspective={problemColorFilter}
              onMomentClick={handleSelectCurveMove}
              selectedMoveNumber={selectedProblemMoveNumber || visibleMoveNumber}
            />
          </section>
        )}

        <section className="rounded-lg border border-black/10 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-lg font-black">本手讲解</h2>
            <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-black text-slate-600">
              {selectedCommentMove
                ? `${selectedCommentMove.number}. ${colorLabel(selectedCommentMove.color)} ${displayMovePointLabel(selectedCommentMove)}`
                : "未选择"}
            </span>
          </div>
          <textarea
            className="mt-3 min-h-56 w-full resize-y rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-sm font-semibold leading-6 text-slate-800 outline-none transition focus:border-jade focus:bg-white disabled:cursor-not-allowed disabled:opacity-60"
            disabled={!selectedCommentMove || busy || loading}
            maxLength={5000}
            onChange={(event) => setCommentDraft(event.target.value)}
            placeholder={selectedCommentMove ? "输入这一手的讲解" : "暂无可编辑落子"}
            value={commentDraft}
          />
          <div className="mt-3 flex items-center justify-between gap-3">
            <span className="text-xs font-bold text-slate-400">{commentDraft.length}/5000</span>
            <div className="flex items-center gap-2">
              <button
                className="rounded-md bg-slate-900 px-3 py-2 text-sm font-bold text-white transition hover:bg-slate-800 disabled:opacity-45"
                disabled={!canRequestSingleMoveReview}
                onClick={handleAiMoveReview}
                type="button"
              >
                {singleMoveReviewLoading ? `AI讲解中(${singleMoveReviewLoadingSeconds}s)` : "AI讲解"}
              </button>
              <button
                className="rounded-md bg-jade px-4 py-2 text-sm font-bold text-white transition hover:bg-[#285f63] disabled:opacity-45"
                disabled={!selectedCommentMove || busy || loading || singleMoveReviewLoading}
                onClick={handleSaveComment}
                type="button"
              >
                保存讲解
              </button>
            </div>
          </div>
        </section>

        <RecentMovesPanel
          aiThinking={aiThinking}
          aiThinkingElapsedSeconds={aiThinkingElapsedSeconds}
          commentMoveKeyFor={commentMoveKeyFor}
          handleSelectCommentMove={handleSelectCommentMove}
          isViewingLatest={isViewingLatest}
          selectedCommentMove={selectedCommentMove}
          visibleMoves={visibleMoves}
        />
      </aside>

      <div className="flex min-h-[calc(100vh-116px)] items-start justify-center lg:sticky lg:top-[92px] lg:h-[calc(100vh-112px)] lg:min-h-0 lg:items-center">
        <GoBoard
          disabled={boardDisabled}
          deadStones={temporaryBoardActive ? [] : game?.dead_stones || []}
          moves={boardMoves}
          nextColor={boardNextColor}
          onPlay={handleBoardPlay}
          recommendationMarkers={temporaryBoardActive ? [] : recommendationMarkers}
          setupStones={setupStones}
          territoryMarkers={temporaryBoardActive ? [] : territoryMarkers}
          trainingMarkers={trainingMarkers}
          variationMarkers={reviewTrainingActive ? [] : variationPreviewMarkers}
        />
      </div>

      <aside className="grid content-start gap-4 lg:sticky lg:top-[92px]">
        <section className="rounded-lg border border-black/10 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between gap-3">
            <div>
              <p className="text-sm font-bold text-slate-500">当前手番</p>
              <div className="mt-2 flex items-center gap-3">
                {!gameEnded && !isScoringConfirmation && (
                  <span
                    className={[
                      "size-8 rounded-full shadow",
                      boardNextColor === "white" ? "stone-white" : "stone-black",
                    ].join(" ")}
                  />
                )}
                <strong className="text-2xl">
                  {gameEnded
                    ? "棋局已结束"
                    : isScoringConfirmation
                      ? "死子确认"
                      : reviewTrainingActive
                        ? `训练：${colorLabel(boardNextColor)}`
                        : variationReplayActive
                          ? `变化：${colorLabel(boardNextColor)}`
                        : colorLabel(nextColor)}
                </strong>
              </div>
              <div
                className={[
                  "mt-2 h-16 space-y-1 text-sm font-bold leading-5",
                  gameEnded || isScoringConfirmation ? "text-slate-500" : "text-transparent",
                ].join(" ")}
                aria-hidden={!gameEnded && !isScoringConfirmation}
              >
                <p>
                  {isScoringConfirmation
                    ? `${colorLabel(pendingScoringColor || "black")}待确认死子`
                    : `结果：${game?.result || "待计算"}`}
                </p>
                <p>{finalScoreLines[0]}</p>
                <p>{finalScoreLines[1]}</p>
              </div>
            </div>
            <div className="grid w-32 gap-2">
              <button
                className="h-10 rounded-md border border-black/10 px-3 text-sm font-bold text-slate-700 transition hover:border-jade hover:text-jade disabled:opacity-50"
                disabled={busy}
                onClick={() => {
                  setNewGameTimePreset("none");
                  setNewGameMode("classroom");
                  setShowNewGameDialog(true);
                }}
                type="button"
              >
                新棋局
              </button>
            </div>
          </div>

          <div className="mt-4 grid grid-cols-3 gap-2">
            <Stat label="黑子" value={blackCount} />
            <Stat label="白子" value={whiteCount} />
            <Stat
              label={reviewTrainingActive ? "训练" : variationReplayActive ? "变化" : researchMode ? "研究" : "手数"}
              value={reviewTrainingActive ? `${reviewTraining.attempt ? 1 : 0}/1` : variationReplayActive ? `${variationReplayStep}/${variationReplayTotal}` : researchMode ? `${researchViewMoveNumber}/${researchMoveCount}` : `${visibleMoveNumber}/${totalMoveCount}`}
            />
          </div>

          <div className="mt-3 grid grid-cols-2 gap-2">
            <ClockStat
              active={!temporaryBoardActive && !gameEnded && !isScoringConfirmation && isViewingLatest && nextColor === "black"}
              color="black"
              state={timeState.black}
              timeControl={timeControl}
              turnElapsedMs={turnElapsedMs}
            />
            <ClockStat
              active={!temporaryBoardActive && !gameEnded && !isScoringConfirmation && isViewingLatest && nextColor === "white"}
              color="white"
              state={timeState.white}
              timeControl={timeControl}
              turnElapsedMs={turnElapsedMs}
            />
          </div>

          <div className="mt-4 grid grid-cols-2 gap-2">
            <button
              aria-pressed={showPosition}
              className={[
                "rounded-md px-4 py-3 font-bold transition disabled:opacity-45",
                isAiTutor ? "" : "col-span-2",
                showPosition
                  ? "bg-jade text-white hover:bg-[#285f63]"
                  : "bg-slate-100 text-slate-800 hover:bg-slate-200",
              ].join(" ")}
              disabled={busy || loading || !game || positionLoading || !isViewingLatest || isSgfReplay || researchMode}
              onClick={togglePosition}
              type="button"
            >
              {positionLoading ? `形势分析中(${positionLoadingSeconds}s)` : "形势"}
            </button>
            {isAiTutor && (
              <button
                className="rounded-md bg-blue-500 px-4 py-3 font-bold text-white transition hover:bg-blue-600 disabled:opacity-45"
                disabled={busy || loading || !game || gameEnded || !isViewingLatest}
                onClick={requestAiHint}
                type="button"
              >
                AI支招
              </button>
            )}
            {isScoringConfirmation ? (
              <>
                <div className="col-span-2 rounded-md bg-slate-100 px-4 py-3 text-center font-bold text-slate-700">
                  AI标记 {deadStoneCount} 子
                </div>
                <div className="col-span-2 grid grid-cols-2 gap-2">
                  <ConfirmationBadge color="black" confirmed={confirmedScoringColors.has("black")} />
                  <ConfirmationBadge color="white" confirmed={confirmedScoringColors.has("white")} />
                </div>
                <button
                  className="rounded-md bg-slate-800 px-4 py-3 font-bold text-white transition hover:bg-slate-700 disabled:opacity-45"
                  disabled={busy || loading || !game || !pendingScoringColor}
                  onClick={confirmScore}
                  type="button"
                >
                  {pendingScoringColor ? `${colorLabel(pendingScoringColor)}确认` : "等待计分"}
                </button>
                <button
                  className="rounded-md bg-jade px-4 py-3 font-bold text-white transition hover:bg-[#285f63] disabled:opacity-45"
                  disabled={busy || loading || !game}
                  onClick={disputeScoring}
                  type="button"
                >
                  异议继续
                </button>
              </>
            ) : (
              <>
                <button
                  className="rounded-md bg-jade px-4 py-3 font-bold text-white transition hover:bg-[#285f63] disabled:opacity-45"
                  disabled={busy || loading || !game || gameEnded || isAiTurn || !isViewingLatest || researchMode}
                  onClick={pass}
                  type="button"
                >
                  停一手
                </button>
                <button
                  className="rounded-md bg-slate-800 px-4 py-3 font-bold text-white transition hover:bg-slate-700 disabled:opacity-45"
                  disabled={busy || loading || !game || gameEnded || isAiTurn || !isViewingLatest || researchMode}
                  onClick={resign}
                  type="button"
                >
                  认输
                </button>
              </>
            )}
            <div className="col-span-2 grid grid-cols-6 gap-1">
              <ReplayButton
                disabled={temporaryBoardActive || busy || loading || !game || !canReplayBack}
                label="|<"
                onClick={isSgfReplay ? sgfReplayToStart : moveViewToStart}
                title="退到初始状态"
              />
              <ReplayButton
                disabled={temporaryBoardActive || busy || loading || !game || !canReplayBack}
                label="<<"
                onClick={() => (isSgfReplay ? sgfReplayBy(-5) : moveViewBy(-5))}
                title="退5步"
              />
              <ReplayButton
                disabled={temporaryBoardActive || busy || loading || !game || !canReplayBack}
                label="<"
                onClick={() => (isSgfReplay ? sgfReplayBy(-1) : moveViewBy(-1))}
                title="退一步"
              />
              <ReplayButton
                disabled={temporaryBoardActive || busy || loading || !game || !canReplayForward}
                label=">"
                onClick={() => (isSgfReplay ? sgfReplayBy(1) : moveViewBy(1))}
                title="进一步"
              />
              <ReplayButton
                disabled={temporaryBoardActive || busy || loading || !game || !canReplayForward}
                label=">>"
                onClick={() => (isSgfReplay ? sgfReplayBy(5) : moveViewBy(5))}
                title="前进5步"
              />
              <ReplayButton
                disabled={temporaryBoardActive || busy || loading || !game || !canReplayForward}
                label=">|"
                onClick={isSgfReplay ? sgfReplayToEnd : moveViewToEnd}
                title="前进到最后一步"
              />
            </div>
            {isSgfReplay && (
              <SgfBranchPanel
                branches={sgfReplayBranches}
                onSelect={selectSgfBranch}
              />
            )}
            <button
              aria-pressed={researchMode}
              className={[
                "col-span-2 rounded-md px-4 py-3 font-bold transition disabled:opacity-45",
                researchMode
                  ? "bg-slate-800 text-white hover:bg-slate-700"
                  : "bg-slate-100 text-slate-800 hover:bg-slate-200",
              ].join(" ")}
              disabled={temporaryBoardActive || busy || loading || !game || (!researchMode && !canStartResearch)}
              onClick={toggleResearch}
              type="button"
            >
              {researchMode ? "结束研究" : "研究"}
            </button>
            <button
              className="rounded-md bg-slate-100 px-4 py-3 font-bold text-slate-800 transition hover:bg-slate-200 disabled:opacity-45"
              disabled={temporaryBoardActive || busy || loading || !game || persistedMoves.length === 0 || !isViewingLatest || isSgfReplay || researchMode}
              onClick={undoTurn}
              type="button"
            >
              悔一步
            </button>
            <button
              className="rounded-md bg-[#9a3d2d] px-4 py-3 font-bold text-white transition hover:bg-[#873426] disabled:opacity-45"
              disabled={temporaryBoardActive || busy || !hasClearableBoard || researchMode}
              onClick={clear}
              type="button"
            >
              清空
            </button>
            <button
              className="rounded-md bg-slate-100 px-4 py-3 font-bold text-slate-800 transition hover:bg-slate-200 disabled:opacity-45"
              disabled={temporaryBoardActive || busy || loading || !game || researchMode}
              onClick={() => sgfFileInputRef.current?.click()}
              type="button"
            >
              导入SGF
            </button>
            <input
              accept=".sgf,application/x-go-sgf,text/plain"
              className="hidden"
              onChange={handleSgfFileChange}
              ref={sgfFileInputRef}
              type="file"
            />
            <button
              className="rounded-md bg-slate-100 px-4 py-3 font-bold text-slate-800 transition hover:bg-slate-200 disabled:opacity-45"
              disabled={temporaryBoardActive || busy || loading || !game || researchMode}
              onClick={exportSgf}
              type="button"
            >
              导出SGF
            </button>
          </div>

          {!researchMode && showPosition && isViewingLatest && (
            <div className="mt-3">
              <PositionPanel judgment={positionJudgment} loading={positionLoading} />
            </div>
          )}

          <div className="mt-2 min-h-10" aria-live="polite">
            <div
              className={[
                "rounded-md border px-3 py-2 text-sm font-semibold transition-opacity duration-150",
                error
                  ? "border-red-200 bg-red-50 text-red-700 opacity-100"
                  : notice
                    ? "border-emerald-200 bg-emerald-50 text-emerald-700 opacity-100"
                  : "pointer-events-none border-transparent bg-transparent text-transparent opacity-0",
              ].join(" ")}
            >
              {error || notice || "规则提示占位"}
            </div>
          </div>
        </section>

      </aside>
      {showNewGameDialog && (
        <NewGameDialog
          busy={busy}
          onClose={() => setShowNewGameDialog(false)}
          onSideChange={setNewGameSide}
          onStart={async () => {
            const playerColor = newGameSide === "random"
              ? (Math.random() < 0.5 ? "black" : "white")
              : newGameSide;
            const createdGame = await newGame({
              handicap_count: 0,
              game_mode: newGameMode,
              player_color: playerColor,
              time_control: timeControlForPreset(newGameTimePreset),
            });
            if (createdGame) {
              setShowNewGameDialog(false);
            }
          }}
          onTimeChange={setNewGameTimePreset}
          onModeChange={setNewGameMode}
          selectedMode={newGameMode}
          selectedSide={newGameSide}
          selectedTimePreset={newGameTimePreset}
        />
      )}
    </main>
  );
}

function AiRecommendationPanel({ analysis, loading }) {
  const recommendations = analysis?.recommendations || [];
  const bestRecommendation = recommendations[0] || null;
  if (loading && !analysis) {
    return (
      <div className="mt-3 rounded-md border border-slate-200 bg-slate-50 px-3 py-3 text-sm font-bold text-slate-500">
        KataGo 正在分析
      </div>
    );
  }

  if (!analysis) {
    return (
      <div className="mt-3 rounded-md border border-slate-200 bg-slate-50 px-3 py-3 text-sm font-bold text-slate-500">
        暂无推荐
      </div>
    );
  }

  return (
    <div className="mt-3 grid gap-3">
      {bestRecommendation ? (
        <div className="rounded-md border border-jade/20 bg-jade/5 p-3">
          <div className="flex items-center justify-between gap-3">
            <div>
              <p className="text-[11px] font-black uppercase tracking-[0.18em] text-jade">
                首选推荐
              </p>
              <strong className="mt-1 block text-xl">{displayCoord(bestRecommendation.move)}</strong>
            </div>
            <span className="rounded-full bg-white px-2.5 py-1 text-xs font-black text-slate-600">
              总访问 {analysis.root?.visits ?? "-"}
            </span>
          </div>
          <div className="mt-3 grid grid-cols-3 gap-2">
            <MiniMetric label="胜率" value={formatPercent(bestRecommendation.winrate_percent)} />
            <MiniMetric label="目差" value={formatSignedScore(bestRecommendation.score_lead)} />
            <MiniMetric label="访问" value={bestRecommendation.visits ?? "-"} />
          </div>
        </div>
      ) : (
        <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
          <p className="text-xs font-black text-slate-500">当前局面评估</p>
          <div className="mt-2 grid grid-cols-3 gap-2">
            <MiniMetric label="胜率" value={formatPercent(analysis.root?.winrate_percent)} />
            <MiniMetric label="目差" value={formatSignedScore(analysis.root?.score_lead)} />
            <MiniMetric label="总访问" value={analysis.root?.visits ?? "-"} />
          </div>
        </div>
      )}
      {recommendations.length === 0 ? (
        <div className="rounded-md border border-slate-200 bg-slate-50 px-3 py-3 text-sm font-bold text-slate-500">
          没有返回候选点
        </div>
      ) : (
        <ol className="grid max-h-[136px] gap-2 overflow-auto pr-1">
          {recommendations.map((item, index) => (
            <li
              className="rounded-md border border-slate-200 bg-slate-50 px-3 py-3"
              key={`${item.move}-${index}`}
            >
              <div className="flex items-center justify-between gap-3">
                <strong className="text-base">{index + 1}. {displayCoord(item.move)}</strong>
                <span className="rounded-full bg-white px-2 py-0.5 text-xs font-black text-slate-600">
                  {item.visits ?? 0} visits
                </span>
              </div>
              <div className="mt-2 grid grid-cols-2 gap-2 text-xs font-black text-slate-600">
                <span>胜率 {formatPercent(item.winrate_percent)}</span>
                <span>目差 {formatSignedScore(item.score_lead)}</span>
              </div>
              <p className="mt-2 rounded-md bg-white px-2 py-2 text-xs font-semibold leading-5 text-slate-600">
                变化图：{formatPv(item.pv)}
              </p>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

function WholeGameReviewPanel({
  batchReviewState,
  review,
  loading,
  onBatchProblemReview,
  onProblemClick,
  onProblemColorChange,
  onProblemReview,
  onProblemSelectionChange,
  onProblemSeverityChange,
  onToggleAllProblemSelection,
  problemColor,
  problemSeverity,
  reviewingMoveNumber,
  selectedMoveNumbers,
  selectedProblemMoveNumber,
}) {
  const problems = review?.problems || [];
  const activeColor = problemColor === "white" ? "white" : "black";
  const activeSeverity = PROBLEM_SEVERITY_FILTERS.some(([value]) => value === problemSeverity) ? problemSeverity : "all";
  const blackProblems = problems.filter((problem) => problem.color === "black");
  const whiteProblems = problems.filter((problem) => problem.color === "white");
  const colorProblems = problems.filter((problem) => problem.color === activeColor);
  const visibleProblems = colorProblems.filter(
    (problem) => activeSeverity === "all" || problem.severity === activeSeverity,
  );
  const severityCounts = Object.fromEntries(
    PROBLEM_SEVERITY_FILTERS.map(([severity]) => [
      severity,
      severity === "all"
        ? colorProblems.length
        : colorProblems.filter((problem) => problem.severity === severity).length,
    ]),
  );
  const selectedCount = visibleProblems.filter((problem) => selectedMoveNumbers?.has(problem.move_number)).length;
  const allSelected = visibleProblems.length > 0 && visibleProblems.every((problem) => selectedMoveNumbers?.has(problem.move_number));
  const batchActive = Boolean(batchReviewState?.active);
  const analyzedMoveMetric =
    review?.analyzed_move_count != null && review?.move_count != null
      ? `${review.analyzed_move_count}/${review.move_count}`
      : review?.analyzed_move_count ?? "-";
  if (loading && !review) {
    return (
      <div className="mt-3 rounded-md border border-slate-200 bg-slate-50 px-3 py-3 text-sm font-bold text-slate-500">
        后台正在逐手分析
      </div>
    );
  }

  if (!review) {
    return (
      <div className="mt-3 rounded-md border border-slate-200 bg-slate-50 px-3 py-3 text-sm font-bold leading-6 text-slate-500">
        点击后分析当前分支，生成问题手列表。
      </div>
    );
  }

  return (
    <div className="mt-3 grid gap-3">
      <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
        <p className="text-sm font-bold leading-6 text-slate-700">
          {review.summary?.text || "整盘复盘已完成。"}
        </p>
        <div className="mt-3 grid grid-cols-2 gap-2">
          <MiniMetric label="可分析/总手数" value={analyzedMoveMetric} />
          <MiniMetric label="问题手" value={review.problem_count ?? "-"} />
        </div>
      </div>
      {problems.length === 0 ? (
        <div className="rounded-md border border-slate-200 bg-white px-3 py-3 text-sm font-bold text-slate-500">
          暂无明显问题手
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-2">
            <ProblemColorTab
              active={activeColor === "black"}
              count={blackProblems.length}
              label="黑问题手"
              onClick={() => onProblemColorChange?.("black")}
            />
            <ProblemColorTab
              active={activeColor === "white"}
              count={whiteProblems.length}
              label="白问题手"
              onClick={() => onProblemColorChange?.("white")}
            />
          </div>
          <div className="grid grid-cols-3 gap-2">
            {PROBLEM_SEVERITY_FILTERS.map(([severity, label]) => (
              <ProblemSeverityFilterButton
                active={activeSeverity === severity}
                count={severityCounts[severity] || 0}
                key={severity}
                label={label}
                onClick={() => onProblemSeverityChange?.(severity)}
              />
            ))}
          </div>
          <div className="rounded-md border border-slate-200 bg-white p-3">
            <div className="flex items-center justify-between gap-2">
              <button
                className="rounded-md bg-slate-100 px-3 py-2 text-xs font-black text-slate-700 transition hover:bg-slate-200 disabled:opacity-45"
                disabled={batchActive || visibleProblems.length === 0}
                onClick={onToggleAllProblemSelection}
                type="button"
              >
                {allSelected ? "取消全选" : "全选问题手"}
              </button>
              <button
                className="rounded-md bg-slate-900 px-3 py-2 text-xs font-black text-white transition hover:bg-slate-800 disabled:opacity-45"
                disabled={batchActive || selectedCount === 0}
                onClick={onBatchProblemReview}
                type="button"
              >
                {batchActive
                  ? `批量讲解中 ${batchReviewState.completed}/${batchReviewState.total}`
                  : `批量AI讲解(${selectedCount})`}
              </button>
            </div>
            {(batchActive || batchReviewState?.message) && (
              <p className="mt-2 text-xs font-bold leading-5 text-slate-500">
                {batchActive
                  ? `正在讲解第 ${batchReviewState.currentMoveNumber || "-"} 手，完成 ${batchReviewState.completed}，失败 ${batchReviewState.failed}。`
                  : batchReviewState.message}
              </p>
            )}
          </div>
          {visibleProblems.length === 0 ? (
            <div className="rounded-md border border-slate-200 bg-white px-3 py-3 text-sm font-bold text-slate-500">
              暂无{activeColor === "black" ? "黑棋" : "白棋"}{problemSeverityLabel(activeSeverity)}问题手
            </div>
          ) : (
          <ol className="grid max-h-[280px] gap-2 overflow-auto pr-1">
            {visibleProblems.map((problem) => {
              const batchStatus = batchReviewState?.statusByMove?.[problem.move_number];
              return (
                <li key={`${problem.move_number}-${problem.coord}`}>
                  <div
                    className={[
                      "rounded-md border bg-slate-50 px-3 py-3 transition hover:border-jade",
                      selectedProblemMoveNumber === problem.move_number
                        ? "border-jade ring-2 ring-jade/15"
                        : "border-slate-200",
                    ].join(" ")}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex min-w-0 items-center gap-2">
                        <input
                          aria-label={`选择第 ${problem.move_number} 手进行批量 AI 讲解`}
                          checked={selectedMoveNumbers?.has(problem.move_number) || false}
                          className="size-4 rounded border-slate-300 text-jade focus:ring-jade disabled:opacity-45"
                          disabled={batchActive}
                          onChange={() => onProblemSelectionChange(problem)}
                          type="checkbox"
                        />
                        <button
                          className="min-w-0 text-left"
                          onClick={() => onProblemClick(problem)}
                          type="button"
                        >
                          <strong className="block truncate text-sm">
                            {problem.move_number}. {colorLabel(problem.color)} {displayCoord(problem.coord)}
                          </strong>
                        </button>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        <BatchStatusBadge status={batchStatus} />
                        <span className={mistakeTypeBadgeClass(problem.mistake_type)}>
                          {problem.mistake_type_label || "未分类"}
                        </span>
                        <span className={severityBadgeClass(problem.severity)}>
                          {problem.severity_label}
                        </span>
                        <button
                          className="rounded-full bg-slate-900 px-2.5 py-1 text-[11px] font-black text-white transition hover:bg-slate-800 disabled:opacity-45"
                          disabled={batchActive || reviewingMoveNumber === problem.move_number}
                          onClick={() => onProblemReview(problem)}
                          type="button"
                        >
                          {reviewingMoveNumber === problem.move_number ? "讲解中" : "AI讲解"}
                        </button>
                      </div>
                    </div>
                    <button
                      className="mt-2 block w-full text-left"
                      onClick={() => onProblemClick(problem)}
                      type="button"
                    >
                      <div className="grid grid-cols-2 gap-2 text-xs font-black text-slate-600">
                        <span>首选 {displayCoord(problem.best_move)}</span>
                        <span>目差损失 {formatLoss(problem.score_loss)}</span>
                        <span>胜率损失 {formatPercentLoss(problem.winrate_loss)}</span>
                        <span>{problem.actual_in_recommendations ? "候选内" : "候选外"}</span>
                      </div>
                      <p className="mt-2 text-xs font-semibold leading-5 text-slate-600">
                        {displayCoordText(problem.reason)}
                      </p>
                      {problem.mistake_type_reason && (
                        <p className="mt-1 text-xs font-semibold leading-5 text-slate-500">
                          分类：{displayCoordText(problem.mistake_type_reason)}
                        </p>
                      )}
                    </button>
                    {problem.best_pv?.length > 0 && (
                      <p className="mt-2 rounded-md bg-white px-2 py-2 text-xs font-semibold leading-5 text-slate-600">
                        首选变化：{formatPv(problem.best_pv)}
                      </p>
                    )}
                  </div>
                </li>
              );
            })}
          </ol>
          )}
        </>
      )}
    </div>
  );
}

function ProblemColorTab({ active, count, label, onClick }) {
  return (
    <button
      aria-pressed={active}
      className={[
        "rounded-md px-3 py-2 text-sm font-black transition",
        active
          ? "bg-slate-900 text-white"
          : "bg-white text-slate-600 ring-1 ring-inset ring-slate-200 hover:bg-slate-50",
      ].join(" ")}
      onClick={onClick}
      type="button"
    >
      <span>{label}</span>
      <span
        className={[
          "ml-2 rounded-full px-2 py-0.5 text-xs",
          active ? "bg-white/15 text-white" : "bg-slate-100 text-slate-500",
        ].join(" ")}
      >
        {count}
      </span>
    </button>
  );
}

function ProblemSeverityFilterButton({ active, count, label, onClick }) {
  return (
    <button
      aria-pressed={active}
      className={[
        "rounded-md px-2 py-2 text-xs font-black transition",
        active
          ? "bg-jade text-white"
          : "bg-white text-slate-600 ring-1 ring-inset ring-slate-200 hover:bg-slate-50",
      ].join(" ")}
      onClick={onClick}
      type="button"
    >
      <span>{label}</span>
      <span
        className={[
          "ml-1 rounded-full px-1.5 py-0.5 text-[10px]",
          active ? "bg-white/20 text-white" : "bg-slate-100 text-slate-500",
        ].join(" ")}
      >
        {count}
      </span>
    </button>
  );
}

function ProblemMoveDiagnosisPanel({
  curve,
  onClearVariation,
  onExitTraining,
  onReturnToProblem,
  onResetTraining,
  onShowVariation,
  onStartTraining,
  onVariationReplayBy,
  onVariationReplayToEnd,
  onVariationReplayToStart,
  previewActive,
  problem,
  trainingState,
  variationReplayStep = 0,
  variationReplayTotal = 0,
}) {
  if (!problem) {
    return (
      <section className="rounded-lg border border-black/10 bg-white p-4 shadow-sm">
        <div className="flex items-center justify-between gap-3">
          <h2 className="text-lg font-black">本手诊断</h2>
          <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-black text-slate-500">
            未选择
          </span>
        </div>
        <p className="mt-3 rounded-md border border-slate-200 bg-slate-50 px-3 py-3 text-sm font-bold leading-6 text-slate-500">
          点击上方问题手后，这里会展示该手落子前后的胜率、目差和 KataGo 首选对比。
        </p>
      </section>
    );
  }

  const points = curve?.points || [];
  const beforePoint = points.find((point) => point.turn === problem.move_number - 1);
  const afterPoint = points.find((point) => point.turn === problem.move_number);
  const beforeWinrate = colorWinrate(beforePoint, problem.color);
  const afterWinrate = colorWinrate(afterPoint, problem.color);
  const winrateDelta = numberDelta(beforeWinrate, afterWinrate);
  const beforeScore = colorScoreLead(beforePoint, problem.color);
  const afterScore = colorScoreLead(afterPoint, problem.color);
  const scoreDelta = numberDelta(beforeScore, afterScore);
  const actualMove = problem.actual_move || problem.coord || "-";
  const bestMove = problem.best_move || "-";
  const actualMoveLabel = displayCoord(actualMove);
  const bestMoveLabel = displayCoord(bestMove);

  return (
    <section className="rounded-lg border border-black/10 bg-white p-4 shadow-sm">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-black">本手诊断</h2>
          <p className="mt-1 text-xs font-bold text-slate-500">
            第 {problem.move_number} 手 · {colorLabel(problem.color)} {actualMoveLabel}
          </p>
        </div>
        <span className={severityBadgeClass(problem.severity)}>
          {problem.severity_label || "待判断"}
        </span>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <span className={mistakeTypeBadgeClass(problem.mistake_type)}>
          {problem.mistake_type_label || "未分类"}
        </span>
        <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-black text-slate-600">
          {problem.actual_in_recommendations ? "实战在候选内" : "实战未进候选"}
        </span>
      </div>

      <div className="mt-3 grid grid-cols-2 gap-2">
        <DiagnosticMoveCard label="实战" move={actualMoveLabel} tone="actual" />
        <DiagnosticMoveCard label="KataGo首选" move={bestMoveLabel} tone="best" />
      </div>

      <div className="mt-3 grid grid-cols-2 gap-2">
        <DiagnosticMetric
          detail={deltaPercentLabel(winrateDelta)}
          label="胜率变化"
          value={`${formatPercent(beforeWinrate)} → ${formatPercent(afterWinrate)}`}
        />
        <DiagnosticMetric
          detail={deltaScoreLabel(scoreDelta)}
          label="目差变化"
          value={`${formatSignedScore(beforeScore)} → ${formatSignedScore(afterScore)}`}
        />
      </div>

      <div className="mt-3 grid grid-cols-2 gap-2">
        <DiagnosticMetric
          detail="相对首选"
          label="胜率损失"
          value={formatPercentLoss(problem.winrate_loss)}
        />
        <DiagnosticMetric
          detail="相对首选"
          label="目差损失"
          value={`${formatLoss(problem.score_loss)} 目`}
        />
      </div>

      <p className="mt-3 rounded-md bg-slate-50 px-3 py-2 text-xs font-semibold leading-5 text-slate-600">
        {displayCoordText(problem.reason)}
      </p>
      {problem.mistake_type_reason && (
        <p className="mt-2 rounded-md bg-white px-3 py-2 text-xs font-semibold leading-5 text-slate-500 ring-1 ring-inset ring-slate-200">
          分类依据：{displayCoordText(problem.mistake_type_reason)}
        </p>
      )}
      <p className="mt-2 rounded-md bg-emerald-50 px-3 py-2 text-xs font-semibold leading-5 text-emerald-800">
        首选变化：{formatPv(problem.best_pv)}
      </p>
      {REVIEW_TRAINING_ENABLED && (
        <ReviewTrainingPanel
          onExit={onExitTraining}
          onReset={onResetTraining}
          onStart={() => onStartTraining?.(problem)}
          problem={problem}
          trainingState={trainingState}
        />
      )}
      <div className="mt-3 flex items-center justify-between gap-2">
        <span className="text-xs font-bold text-slate-500">
          {previewActive ? `首选变化 ${variationReplayStep}/${variationReplayTotal}` : "首选变化"}
        </span>
        <div className="flex items-center gap-2">
          {previewActive ? (
            <>
              <button
                className="rounded-md bg-slate-100 px-2.5 py-2 text-xs font-black text-slate-700 transition hover:bg-slate-200 disabled:opacity-45"
                disabled={variationReplayStep <= 0}
                onClick={onVariationReplayToStart}
                title="回到变化图起点"
                type="button"
              >
                |&lt;
              </button>
              <button
                className="rounded-md bg-slate-100 px-2.5 py-2 text-xs font-black text-slate-700 transition hover:bg-slate-200 disabled:opacity-45"
                disabled={variationReplayStep <= 0}
                onClick={() => onVariationReplayBy?.(-1)}
                title="变化图退一步"
                type="button"
              >
                &lt;
              </button>
              <button
                className="rounded-md bg-slate-900 px-2.5 py-2 text-xs font-black text-white transition hover:bg-slate-800 disabled:opacity-45"
                disabled={variationReplayStep >= variationReplayTotal}
                onClick={() => onVariationReplayBy?.(1)}
                title="变化图进一步"
                type="button"
              >
                &gt;
              </button>
              <button
                className="rounded-md bg-slate-900 px-2.5 py-2 text-xs font-black text-white transition hover:bg-slate-800 disabled:opacity-45"
                disabled={variationReplayStep >= variationReplayTotal}
                onClick={onVariationReplayToEnd}
                title="走完变化图"
                type="button"
              >
                &gt;|
              </button>
              <button
                className="rounded-md bg-slate-100 px-3 py-2 text-xs font-black text-slate-700 transition hover:bg-slate-200"
                onClick={onClearVariation}
                type="button"
              >
                退出
              </button>
              <button
                className="rounded-md bg-jade px-3 py-2 text-xs font-black text-white transition hover:bg-[#285f63]"
                onClick={() => onReturnToProblem?.(problem)}
                type="button"
              >
                回到问题手
              </button>
            </>
          ) : (
            <button
              className="rounded-md bg-emerald-600 px-3 py-2 text-xs font-black text-white transition hover:bg-emerald-700 disabled:opacity-45"
              disabled={!Array.isArray(problem.best_pv) || problem.best_pv.length === 0}
              onClick={() => onShowVariation?.(problem)}
              type="button"
            >
              上盘首选变化
            </button>
          )}
        </div>
      </div>
      {previewActive && (
        <p className="mt-2 rounded-md bg-slate-50 px-3 py-2 text-xs font-semibold leading-5 text-slate-600">
          棋盘正在展示 KataGo 首选变化。透明编号是尚未上盘的后续手，实体编号是已经推进到棋盘上的变化手。
        </p>
      )}
    </section>
  );
}

function DiagnosticMoveCard({ label, move, tone }) {
  const toneClass = tone === "best"
    ? "bg-emerald-50 text-emerald-800 ring-emerald-100"
    : "bg-slate-50 text-slate-800 ring-slate-200";
  return (
    <div className={`rounded-md px-3 py-3 ring-1 ring-inset ${toneClass}`}>
      <span className="text-xs font-black opacity-70">{label}</span>
      <strong className="mt-1 block text-xl">{move}</strong>
    </div>
  );
}

function ReviewTrainingPanel({ onExit, onReset, onStart, problem, trainingState }) {
  const active = Boolean(
    trainingState?.active &&
    trainingState.problem?.move_number === problem?.move_number,
  );
  const actualMove = problem?.actual_move || problem?.coord || "-";
  const bestMove = problem?.best_move || "-";
  const actualMoveLabel = displayCoord(actualMove);
  const bestMoveLabel = displayCoord(bestMove);
  const attempt = active ? trainingState.attempt : null;

  if (!active) {
    return (
      <div className="mt-3 rounded-md border border-blue-100 bg-blue-50 p-3">
        <div className="flex items-center justify-between gap-3">
          <div>
            <p className="text-sm font-black text-blue-800">复盘训练</p>
            <p className="mt-1 text-xs font-semibold leading-5 text-blue-700">
              回到该手之前，先自己找一手。
            </p>
          </div>
          <button
            className="shrink-0 rounded-md bg-blue-600 px-3 py-2 text-xs font-black text-white transition hover:bg-blue-700"
            onClick={onStart}
            type="button"
          >
            开始训练
          </button>
        </div>
      </div>
    );
  }

  if (!attempt) {
    return (
      <div className="mt-3 rounded-md border border-blue-200 bg-blue-50 p-3">
        <div className="flex items-center justify-between gap-3">
          <div>
            <p className="text-sm font-black text-blue-800">
              训练中：第 {problem.move_number} 手
            </p>
            <p className="mt-1 text-xs font-semibold leading-5 text-blue-700">
              请在棋盘上为{colorLabel(problem.color)}选择一手。
            </p>
          </div>
          <button
            className="shrink-0 rounded-md bg-slate-100 px-3 py-2 text-xs font-black text-slate-700 transition hover:bg-slate-200"
            onClick={onExit}
            type="button"
          >
            退出训练
          </button>
        </div>
        {trainingState.error && (
          <p className="mt-2 rounded-md border border-red-100 bg-red-50 px-2 py-2 text-xs font-bold text-red-700">
            {trainingState.error}
          </p>
        )}
      </div>
    );
  }

  const result = reviewTrainingResult(attempt.coord, actualMove, bestMove);
  return (
    <div className="mt-3 rounded-md border border-blue-200 bg-white p-3">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-sm font-black text-slate-900">训练结果</p>
          <p className={`mt-1 text-xs font-bold leading-5 ${result.className}`}>
            {result.text}
          </p>
        </div>
        <button
          className="shrink-0 rounded-md bg-slate-100 px-3 py-2 text-xs font-black text-slate-700 transition hover:bg-slate-200"
          onClick={onExit}
          type="button"
        >
          回到问题手
        </button>
      </div>
      <div className="mt-3 grid grid-cols-3 gap-2">
        <DiagnosticMoveCard label="我的选择" move={displayCoord(attempt.coord)} tone={result.tone} />
        <DiagnosticMoveCard label="实战" move={actualMoveLabel} tone="actual" />
        <DiagnosticMoveCard label="KataGo首选" move={bestMoveLabel} tone="best" />
      </div>
      <button
        className="mt-3 w-full rounded-md bg-blue-600 px-3 py-2 text-xs font-black text-white transition hover:bg-blue-700"
        onClick={onReset}
        type="button"
      >
        再试一次
      </button>
    </div>
  );
}

function DiagnosticMetric({ detail, label, value }) {
  return (
    <div className="rounded-md bg-slate-50 px-3 py-3">
      <span className="text-xs font-black text-slate-500">{label}</span>
      <strong className="mt-1 block text-sm text-slate-900">{value}</strong>
      <span className="mt-1 block text-[11px] font-bold text-slate-500">{detail}</span>
    </div>
  );
}

function BatchStatusBadge({ status }) {
  if (!status) {
    return null;
  }
  const labels = {
    done: "已保存",
    error: "失败",
    queued: "排队",
    running: "讲解中",
  };
  const classes = {
    done: "bg-emerald-100 text-emerald-700",
    error: "bg-red-100 text-red-700",
    queued: "bg-slate-100 text-slate-500",
    running: "bg-blue-100 text-blue-700",
  };
  return (
    <span className={`rounded-full px-2 py-0.5 text-[11px] font-black ${classes[status] || classes.queued}`}>
      {labels[status] || status}
    </span>
  );
}

function WinrateCurvePanel({ curve, onMomentClick, perspective = "black", selectedMoveNumber = null }) {
  const points = curve?.points || [];
  const drops = curve?.drops || [];
  const tesujis = curve?.hidden_tesujis || [];
  const missedTesujis = curve?.missed_tesujis || [];
  const endgameLosses = curve?.endgame_losses || [];
  const curveLabels = curve?.labels || [];
  const activePerspective = perspective === "white" ? "white" : "black";
  const winrateKey = activePerspective === "white" ? "white_winrate" : "black_winrate";
  const perspectiveLabel = activePerspective === "white" ? "白棋胜率" : "黑棋胜率";
  const drawablePoints = points.filter((point) => typeof point[winrateKey] === "number");
  const width = 300;
  const height = 168;
  const padding = 22;
  const chartWidth = width - padding * 2;
  const chartHeight = height - padding * 2 - 16;
  const maxTurn = Math.max(1, ...drawablePoints.map((point) => point.turn || 0));
  const xForTurn = (turn) => padding + (Math.max(0, turn) / maxTurn) * chartWidth;
  const yForWinrate = (winrate) => padding + ((100 - clampNumber(winrate, 0, 100)) / 100) * chartHeight;
  const axisTicks = moveAxisTicks(maxTurn);
  const linePath = drawablePoints
    .map((point, index) => `${index === 0 ? "M" : "L"} ${xForTurn(point.turn).toFixed(1)} ${yForWinrate(point[winrateKey]).toFixed(1)}`)
    .join(" ");
  const markers = [
    ...drops.map((moment) => ({ ...moment, markerColor: "#dc2626", markerLabel: "暴跌" })),
    ...missedTesujis.map((moment) => ({ ...moment, markerColor: "#7c3aed", markerLabel: "错过" })),
    ...endgameLosses.map((moment) => ({ ...moment, markerColor: "#f97316", markerLabel: "官子" })),
    ...tesujis.map((moment) => ({ ...moment, markerColor: "#047857", markerLabel: "妙手" })),
  ];
  const labelMarkers = (curveLabels.length > 0 ? curveLabels : markers.slice(0, 8)).map((moment) => ({
    ...moment,
    ...curveMarkerTone(moment.kind),
  }));
  const highlightList = [
    ...drops.slice(0, 2),
    ...missedTesujis.slice(0, 2),
    ...endgameLosses.slice(0, 2),
    ...tesujis.slice(0, 2),
  ]
    .sort((a, b) => a.move_number - b.move_number);
  const selectedTurn = Number(selectedMoveNumber);
  const selectedPoint = Number.isFinite(selectedTurn)
    ? drawablePoints.find((point) => point.turn === selectedTurn)
    : null;
  const selectedWinrate = selectedPoint?.[winrateKey];
  const selectedX = selectedPoint ? xForTurn(selectedPoint.turn) : null;
  const selectedLabelAnchor = selectedX === null
    ? "middle"
    : selectedX > width - padding - 26
      ? "end"
      : selectedX < padding + 26
        ? "start"
        : "middle";

  if (drawablePoints.length < 2) {
    return (
      <div className="mt-3 rounded-md border border-slate-200 bg-slate-50 px-3 py-3 text-sm font-bold text-slate-500">
        暂无可绘制的胜率曲线
      </div>
    );
  }

  return (
    <div className="mt-3 grid gap-3">
      <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
        <svg
          aria-label={`${perspectiveLabel}曲线`}
          className="h-auto w-full"
          role="img"
          viewBox={`0 0 ${width} ${height}`}
        >
          {[0, 50, 100].map((value) => (
            <g key={value}>
              <line
                stroke={value === 50 ? "#94a3b8" : "#e2e8f0"}
                strokeDasharray={value === 50 ? "4 4" : "0"}
                strokeWidth="1"
                x1={padding}
                x2={width - padding}
                y1={yForWinrate(value)}
                y2={yForWinrate(value)}
              />
              <text
                fill="#64748b"
                fontSize="9"
                fontWeight="700"
                x="2"
                y={yForWinrate(value) + 3}
              >
                {value}
              </text>
            </g>
          ))}
          <line stroke="#cbd5e1" strokeWidth="1" x1={padding} x2={padding} y1={padding} y2={height - padding - 16} />
          <line stroke="#cbd5e1" strokeWidth="1" x1={padding} x2={width - padding} y1={height - padding - 16} y2={height - padding - 16} />
          {axisTicks.map((turn) => (
            <g key={`x-${turn}`}>
              <line
                stroke="#cbd5e1"
                strokeWidth="1"
                x1={xForTurn(turn)}
                x2={xForTurn(turn)}
                y1={height - padding - 16}
                y2={height - padding - 12}
              />
              <text
                fill="#64748b"
                fontSize="8"
                fontWeight="700"
                textAnchor="middle"
                x={xForTurn(turn)}
                y={height - padding}
              >
                {turn}
              </text>
            </g>
          ))}
          <path d={linePath} fill="none" stroke="#1f2937" strokeLinecap="round" strokeLinejoin="round" strokeWidth="2.5" />
          {markers.map((moment) => {
            const point = points[moment.move_number] || null;
            const winrate = point?.[winrateKey];
            if (typeof winrate !== "number") {
              return null;
            }
            return (
              <g
                className="cursor-pointer"
                key={`${moment.kind}-${moment.move_number}-${moment.coord}`}
                onClick={() => onMomentClick(moment)}
              >
                <circle
                  cx={xForTurn(moment.move_number)}
                  cy={yForWinrate(winrate)}
                  fill={moment.markerColor}
                  opacity="0.9"
                  r="5"
                  stroke="#ffffff"
                  strokeWidth="1.5"
                />
                <title>
                  {moment.markerLabel}：第 {moment.move_number} 手 {displayCoord(moment.coord)}，{formatSignedPercent(moment.winrate_delta)}
                </title>
              </g>
            );
          })}
          {labelMarkers.map((moment, index) => {
            const point = points[moment.move_number] || null;
            const winrate = point?.[winrateKey];
            if (typeof winrate !== "number") {
              return null;
            }
            const labelText = curveLabelShort(moment.kind);
            const labelWidth = curveLabelWidth(labelText);
            const baseX = xForTurn(moment.move_number);
            const labelX = clampNumber(baseX, padding + labelWidth / 2, width - padding - labelWidth / 2);
            const pointY = yForWinrate(winrate);
            const labelY = curveLabelY(pointY, index, padding, height - padding - 16);
            return (
              <g
                className="cursor-pointer"
                key={`${moment.kind}-label-${moment.move_number}-${moment.coord}`}
                onClick={() => onMomentClick(moment)}
              >
                <line
                  stroke={moment.markerColor}
                  strokeDasharray="2 2"
                  strokeWidth="1"
                  x1={baseX}
                  x2={labelX}
                  y1={pointY}
                  y2={labelY}
                />
                <rect
                  fill={moment.labelFill}
                  height="17"
                  rx="4"
                  stroke={moment.markerColor}
                  strokeWidth="0.8"
                  width={labelWidth}
                  x={labelX - labelWidth / 2}
                  y={labelY - 10}
                />
                <text
                  fill={moment.labelText}
                  fontSize="8"
                  fontWeight="900"
                  textAnchor="middle"
                  x={labelX}
                  y={labelY + 2}
                >
                  {labelText}
                </text>
                <title>
                  {moment.label || labelText}：第 {moment.move_number} 手 {displayCoord(moment.coord)}，点击跳转
                </title>
              </g>
            );
          })}
          {selectedPoint && typeof selectedWinrate === "number" && (
            <g>
              <line
                stroke="#16a34a"
                strokeWidth="1.8"
                x1={selectedX}
                x2={selectedX}
                y1={padding}
                y2={height - padding - 16}
              />
              <text
                fill="#16a34a"
                fontSize="10"
                fontWeight="900"
                textAnchor={selectedLabelAnchor}
                x={selectedX}
                y={padding - 8}
              >
                {formatPercent(selectedWinrate)}
              </text>
              <text
                fill="#16a34a"
                fontSize="10"
                fontWeight="900"
                textAnchor={selectedLabelAnchor}
                x={selectedX}
                y={height - 3}
              >
                {selectedPoint.turn}
              </text>
            </g>
          )}
        </svg>
        <div className="mt-2 flex items-center justify-between gap-2 text-xs font-bold text-slate-500">
          <span>{perspectiveLabel}</span>
          <span>
            {formatPercent(drawablePoints[0]?.[winrateKey])} → {formatPercent(drawablePoints.at(-1)?.[winrateKey])}
          </span>
        </div>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <MiniMetric label="暴跌点" value={curve.summary?.drop_count ?? drops.length} />
        <MiniMetric label="错过妙手" value={curve.summary?.missed_tesuji_count ?? missedTesujis.length} />
        <MiniMetric label="官子损失" value={curve.summary?.endgame_loss_count ?? endgameLosses.length} />
        <MiniMetric label="隐藏妙手" value={curve.summary?.hidden_tesuji_count ?? tesujis.length} />
      </div>
      {highlightList.length > 0 ? (
        <div className="grid gap-2">
          {highlightList.map((moment) => (
            <button
              className={[
                "rounded-md border px-3 py-2 text-left text-xs font-bold leading-5 transition hover:border-jade",
                moment.kind === "drop"
                  ? "border-red-100 bg-red-50 text-red-700"
                  : moment.kind === "missed_tesuji"
                    ? "border-violet-100 bg-violet-50 text-violet-700"
                    : moment.kind === "endgame_loss"
                      ? "border-orange-100 bg-orange-50 text-orange-700"
                  : "border-emerald-100 bg-emerald-50 text-emerald-700",
              ].join(" ")}
              key={`${moment.kind}-list-${moment.move_number}-${moment.coord}`}
              onClick={() => onMomentClick(moment)}
              type="button"
            >
              <span className="block text-sm font-black">
                {moment.label} · {moment.move_number}. {colorLabel(moment.color)} {displayCoord(moment.coord)}
              </span>
              <span>{moment.reason}</span>
            </button>
          ))}
        </div>
      ) : (
        <p className="rounded-md border border-slate-200 bg-slate-50 px-3 py-3 text-xs font-bold leading-5 text-slate-500">
          暂未识别到明显暴跌点或隐藏妙手。
        </p>
      )}
    </div>
  );
}

function MiniMetric({ label, value }) {
  return (
    <div className="rounded-md bg-slate-50 px-2 py-2 text-center">
      <strong className="block text-base">{value}</strong>
      <span className="text-[11px] font-bold text-slate-500">{label}</span>
    </div>
  );
}

function RecentMovesPanel({
  aiThinking,
  aiThinkingElapsedSeconds,
  commentMoveKeyFor,
  handleSelectCommentMove,
  isViewingLatest,
  selectedCommentMove,
  visibleMoves,
}) {
  return (
    <section className="rounded-lg border border-black/10 bg-white p-4 shadow-sm">
      <h2 className="text-lg font-black">最近落子</h2>
      <ol className="mt-3 grid max-h-72 gap-2 overflow-auto pr-1">
        {visibleMoves.length === 0 && !aiThinking && (
          <li className="rounded-md bg-slate-50 px-3 py-3 text-sm font-semibold text-slate-500">
            暂无记录
          </li>
        )}
        {isViewingLatest && aiThinking && (
          <li className="flex items-center justify-between rounded-md bg-blue-50 px-3 py-2 text-sm font-bold text-blue-700">
            <span className="flex items-center gap-2">
              <span
                className={[
                  "size-3.5 rounded-full",
                  aiThinking.color === "black" ? "bg-black" : "bg-white ring-1 ring-black/30",
                ].join(" ")}
              />
              {aiThinking.number}. {colorLabel(aiThinking.color)}
            </span>
            <span>AI思考中</span>
            <span>{aiThinkingElapsedSeconds}秒</span>
          </li>
        )}
        {visibleMoves.slice(-10).reverse().map((move) => (
          <li
            className={[
              "rounded-md bg-slate-50 text-sm font-bold transition",
              commentMoveKeyFor(selectedCommentMove) === commentMoveKeyFor(move)
                ? "ring-2 ring-jade/40"
                : "",
            ].join(" ")}
            key={commentMoveKeyFor(move) || `${move.number}-${move.coord || movePointLabel(move)}`}
          >
            <button
              className="flex w-full items-center justify-between gap-2 rounded-md px-3 py-2 text-left disabled:cursor-default"
              disabled={!commentMoveKeyFor(move)}
              onClick={() => handleSelectCommentMove(move)}
              type="button"
            >
              <span className="flex items-center gap-2">
                <span
                  className={[
                    "size-3.5 rounded-full",
                    move.color === "black" ? "bg-black" : "bg-white ring-1 ring-black/30",
                  ].join(" ")}
                />
                {move.is_research ? `研究${move.research_number}` : `${move.number}.`} {colorLabel(move.color)}
              </span>
              <span className="ml-auto">{displayMovePointLabel(move)}</span>
              {move.comment && (
                <span className="rounded-full bg-jade/10 px-2 py-0.5 text-xs text-jade">
                  讲解
                </span>
              )}
              {move.captured_stones?.length > 0 && (
                <span className="rounded-full bg-red-50 px-2 py-0.5 text-xs text-red-700">
                  提 {move.captured_stones.length}
                </span>
              )}
            </button>
          </li>
        ))}
      </ol>
    </section>
  );
}

function Stat({ label, value }) {
  return (
    <div className="rounded-md bg-slate-50 px-3 py-3 text-center">
      <strong className="block text-2xl">{value}</strong>
      <span className="text-xs font-bold text-slate-500">{label}</span>
    </div>
  );
}

function ClockStat({ active, color, state, timeControl, turnElapsedMs }) {
  const display = timeDisplayFor(timeControl, state, active, turnElapsedMs);
  return (
    <div
      className={[
        "rounded-md px-3 py-2 text-center transition",
        active ? "bg-jade/10 ring-1 ring-jade/30" : "bg-slate-50",
      ].join(" ")}
    >
      <span className="text-xs font-bold text-slate-500">{colorLabel(color)}用时</span>
      <strong className="mt-1 block text-lg">{display.value}</strong>
      <span className="text-[11px] font-semibold text-slate-500">{display.detail}</span>
    </div>
  );
}

function timeControlForPreset(preset) {
  const option = TIME_CONTROL_OPTIONS.find(([value]) => value === preset);
  return option ? option[2] : TIME_CONTROL_OPTIONS[0][2];
}

function timeDisplayFor(timeControl = {}, state = {}, active, turnElapsedMs = 0) {
  const system = timeControl.system || "none";
  if (system === "none") {
    return { value: "不计时", detail: "棋钟" };
  }

  const activeElapsed = active ? Math.max(0, turnElapsedMs || 0) : 0;
  const mainBefore = Math.max(0, state?.main_time_ms ?? timeControl.main_time_ms ?? 0);

  if (system === "absolute") {
    const remaining = mainBefore - activeElapsed;
    if (state?.timed_out || remaining < 0) {
      return { value: "超时", detail: "包干" };
    }
    return { value: formatDuration(Math.max(0, remaining)), detail: "包干" };
  }

  const periodMs = Math.max(0, timeControl.byoyomi_period_ms || state?.byoyomi_period_ms || 0);
  const periodsBefore = Math.max(0, state?.byoyomi_periods ?? timeControl.byoyomi_periods ?? 0);
  if (state?.timed_out) {
    return { value: "超时", detail: "读秒" };
  }

  if (activeElapsed <= mainBefore) {
    const mainRemaining = mainBefore - activeElapsed;
    if (mainRemaining > 0) {
      return { value: formatDuration(mainRemaining), detail: "主时间" };
    }
  }

  if (!periodMs || !periodsBefore) {
    return { value: "超时", detail: "读秒" };
  }

  const overtimeSpent = Math.max(0, activeElapsed - mainBefore);
  const periodsNeeded = overtimeSpent > 0 ? Math.max(1, Math.ceil(overtimeSpent / periodMs)) : 1;
  if (periodsNeeded > periodsBefore) {
    return { value: "超时", detail: "读秒" };
  }

  const periodsLeft = periodsBefore - Math.max(0, periodsNeeded - 1);
  if (!active || overtimeSpent === 0) {
    return { value: `${periodsLeft}次`, detail: `读秒 ${formatDuration(periodMs)}` };
  }

  const elapsedInPeriod = overtimeSpent % periodMs;
  const periodRemaining = elapsedInPeriod === 0 ? periodMs : periodMs - elapsedInPeriod;
  return { value: formatDuration(periodRemaining), detail: `读秒 ${periodsLeft}次` };
}

function formatDuration(ms) {
  const totalSeconds = Math.max(0, Math.ceil(ms / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}:${String(seconds).padStart(2, "0")}`;
}

function ConfirmationBadge({ color, confirmed }) {
  return (
    <div
      className={[
        "rounded-md px-3 py-2 text-center text-sm font-black",
        confirmed ? "bg-jade/10 text-jade" : "bg-slate-50 text-slate-500",
      ].join(" ")}
    >
      {colorLabel(color)}
      <span className="ml-1">{confirmed ? "已确认" : "待确认"}</span>
    </div>
  );
}

function ReplayButton({ disabled, label, onClick, title }) {
  return (
    <button
      aria-label={title}
      className="h-10 rounded-md bg-slate-100 px-1 text-sm font-black text-slate-800 transition hover:bg-slate-200 disabled:opacity-40"
      disabled={disabled}
      onClick={onClick}
      title={title}
      type="button"
    >
      {label}
    </button>
  );
}

function SgfBranchPanel({ branches, onSelect }) {
  return (
    <div className="col-span-2 rounded-md border border-slate-200 bg-slate-50 p-3">
      <div className="flex items-center justify-between gap-3">
        <span className="text-sm font-black text-slate-800">变化选择</span>
        <span className="text-xs font-bold text-slate-500">
          {branches.length > 0 ? `${branches.length} 个后续变化` : "当前变化结束"}
        </span>
      </div>
      {branches.length > 0 && (
        <div className="mt-2 grid gap-2">
          {branches.map((branch, index) => (
            <button
              className="min-w-0 rounded-md border border-slate-200 bg-white px-3 py-2 text-left text-sm font-bold text-slate-700 transition hover:border-jade hover:text-jade"
              key={branch.id || index}
              onClick={() => onSelect(index)}
              title={branchTitle(branch, index)}
              type="button"
            >
              <span className="block truncate">{branchTitle(branch, index)}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function branchTitle(branch, index) {
  const move = branch?.move || {};
  const name = branch?.name ? ` · ${branch.name}` : "";
  const comment = branch?.comment ? `：${branch.comment}` : "";
  return `${index + 1}. ${colorLabel(move.color)} ${displayMovePointLabel(move)}${name}${comment}`;
}

function formatScore(value) {
  if (typeof value !== "number") {
    return "-";
  }
  return Number.isInteger(value) ? `${value}` : value.toFixed(1);
}

function formatLoss(value) {
  if (typeof value !== "number") {
    return "-";
  }
  return value.toFixed(1);
}

function formatPercentLoss(value) {
  if (typeof value !== "number") {
    return "-";
  }
  return `${value.toFixed(1)}%`;
}

function colorWinrate(point, color) {
  if (!point) {
    return null;
  }
  const key = color === "white" ? "white_winrate" : "black_winrate";
  return typeof point[key] === "number" ? point[key] : null;
}

function colorScoreLead(point, color) {
  if (!point || typeof point.black_score_lead !== "number") {
    return null;
  }
  return color === "white" ? -point.black_score_lead : point.black_score_lead;
}

function numberDelta(before, after) {
  if (typeof before !== "number" || typeof after !== "number") {
    return null;
  }
  return Math.round((after - before) * 10) / 10;
}

function deltaPercentLabel(value) {
  if (typeof value !== "number") {
    return "暂无变化数据";
  }
  if (value < 0) {
    return `下降 ${Math.abs(value).toFixed(1)}%`;
  }
  if (value > 0) {
    return `提升 ${value.toFixed(1)}%`;
  }
  return "基本持平";
}

function deltaScoreLabel(value) {
  if (typeof value !== "number") {
    return "暂无变化数据";
  }
  if (value < 0) {
    return `损失 ${Math.abs(value).toFixed(1)} 目`;
  }
  if (value > 0) {
    return `提升 ${value.toFixed(1)} 目`;
  }
  return "基本持平";
}

function clampNumber(value, min, max) {
  if (typeof value !== "number") {
    return min;
  }
  return Math.min(max, Math.max(min, value));
}

function moveAxisTicks(maxTurn) {
  const total = Math.max(0, Math.floor(Number(maxTurn) || 0));
  if (total <= 0) {
    return [];
  }
  if (total <= 12) {
    return Array.from({ length: total }, (_, index) => index + 1);
  }
  const step = Math.max(1, Math.floor(total / 12));
  const ticks = [];
  for (let turn = 1; turn <= total && ticks.length < 12; turn += step) {
    ticks.push(turn);
  }
  return ticks;
}

function formatSignedPercent(value) {
  if (typeof value !== "number") {
    return "-";
  }
  return `${value > 0 ? "+" : ""}${value.toFixed(1)}%`;
}

function curveMarkerTone(kind) {
  if (kind === "drop") {
    return { markerColor: "#dc2626", labelFill: "#fef2f2", labelText: "#b91c1c" };
  }
  if (kind === "missed_tesuji") {
    return { markerColor: "#7c3aed", labelFill: "#f5f3ff", labelText: "#6d28d9" };
  }
  if (kind === "endgame_loss") {
    return { markerColor: "#f97316", labelFill: "#fff7ed", labelText: "#c2410c" };
  }
  return { markerColor: "#047857", labelFill: "#ecfdf5", labelText: "#047857" };
}

function curveLabelShort(kind) {
  if (kind === "drop") {
    return "暴跌";
  }
  if (kind === "missed_tesuji") {
    return "错过";
  }
  if (kind === "endgame_loss") {
    return "官子";
  }
  return "妙手";
}

function curveLabelWidth(label) {
  return Math.max(34, String(label || "").length * 14 + 12);
}

function curveLabelY(pointY, index, minY, maxY) {
  const preferTop = pointY > minY + 28;
  const offset = index % 2 === 0 ? 18 : 30;
  const y = preferTop ? pointY - offset : pointY + offset;
  return clampNumber(y, minY + 10, maxY - 8);
}

function severityBadgeClass(severity) {
  const base = "rounded-full px-2 py-0.5 text-[11px] font-black";
  if (severity === "blunder") {
    return `${base} bg-red-100 text-red-700`;
  }
  if (severity === "mistake") {
    return `${base} bg-orange-100 text-orange-700`;
  }
  if (severity === "inaccuracy") {
    return `${base} bg-amber-100 text-amber-700`;
  }
  return `${base} bg-slate-200 text-slate-700`;
}

function problemSeverityLabel(severity) {
  if (!severity || severity === "all") {
    return "";
  }
  const option = PROBLEM_SEVERITY_FILTERS.find(([value]) => value === severity);
  return option ? `${option[1]}` : "";
}

function mistakeTypeBadgeClass(type) {
  const base = "rounded-full px-2 py-0.5 text-[11px] font-black";
  const classes = {
    opening_direction: "bg-blue-100 text-blue-700",
    joseki_choice: "bg-violet-100 text-violet-700",
    attack_defense_urgent: "bg-orange-100 text-orange-700",
    life_and_death: "bg-red-100 text-red-700",
    endgame_loss: "bg-amber-100 text-amber-700",
    ko_fight: "bg-fuchsia-100 text-fuchsia-700",
  };
  return `${base} ${classes[type] || "bg-slate-200 text-slate-700"}`;
}

function formatPercent(value) {
  if (typeof value !== "number") {
    return "-";
  }
  return `${value.toFixed(1)}%`;
}

function formatSignedScore(value) {
  if (typeof value !== "number") {
    return "-";
  }
  const rounded = Math.round(value * 10) / 10;
  return rounded > 0 ? `+${rounded.toFixed(1)}` : rounded.toFixed(1);
}

function formatPv(pv) {
  if (!Array.isArray(pv) || pv.length === 0) {
    return "暂无";
  }
  return pv.map(displayCoord).join(" -> ");
}

function reviewTrainingResult(userMove, actualMove, bestMove) {
  if (userMove && bestMove && userMove === bestMove) {
    return {
      className: "text-emerald-700",
      text: "命中 KataGo 首选，可以继续看首选变化确认后续思路。",
      tone: "best",
    };
  }
  if (userMove && actualMove && userMove === actualMove) {
    return {
      className: "text-orange-700",
      text: "你选择了实战手，这正是本次要复盘的问题手；建议对照首选点看损失来源。",
      tone: "actual",
    };
  }
  return {
    className: "text-blue-700",
    text: "你避开了实战手，但还不是 KataGo 首选；可以继续比较目差、胜率和变化图。",
    tone: "user",
  };
}

function reviewTrainingMarkersFor(trainingState) {
  const problem = trainingState?.problem;
  const attempt = trainingState?.attempt;
  if (!problem || !attempt?.coord) {
    return [];
  }

  const items = [
    { coord: attempt.coord, label: "我", tone: "user" },
    { coord: problem.actual_move || problem.coord, label: "实", tone: "actual" },
    { coord: problem.best_move, label: "首", tone: "best" },
  ];
  const groups = new Map();
  items.forEach((item) => {
    const coord = String(item.coord || "").toUpperCase();
    const point = pointFromCoord(coord);
    if (!point) {
      return;
    }
    const current = groups.get(coord) || { ...point, labels: [], tones: [] };
    if (!current.labels.includes(item.label)) {
      current.labels.push(item.label);
    }
    current.tones.push(item.tone);
    groups.set(coord, current);
  });

  return [...groups.values()].map((item) => ({
    x: item.x,
    y: item.y,
    label: item.labels.join("/"),
    tone: item.tones.length > 1 ? "mixed" : item.tones[0],
  }));
}

function finalScoreLinesFor(game, positionJudgment, isViewingLatest, visibleMoveNumber, totalMoves) {
  if (!isViewingLatest) {
    return [`复盘：第 ${visibleMoveNumber} 手`, `总手数：${totalMoves}`];
  }

  if (game?.scoring_status === "confirming") {
    const deadStoneCount = game.dead_stones?.length || 0;
    const confirmedCount = game.scoring_confirmations?.length || 0;
    const nextColor = game.scoring_confirmation_next;
    return [
      `AI标记死子：${deadStoneCount} 子`,
      nextColor ? `双方确认：${confirmedCount}/2，待${colorLabel(nextColor)}` : "双方确认完成",
    ];
  }

  if (!game?.ended_at) {
    return ["计分信息占位", "领先信息占位"];
  }

  const count =
    positionJudgment?.estimated_count ||
    game.scoring_details?.count ||
    game.scoring_details?.chinese_count;

  if (positionJudgment?.source === "katago") {
    const ownership = ownershipCountsForJudgment(positionJudgment);
    return [
      `AI预计目差：${leadTextForJudgment(positionJudgment, undefined, game.komi)}`,
      `棋盘归属：黑 ${formatScore(ownership.black)} 点 / 白 ${formatScore(ownership.white)} 点`,
    ];
  }

  if (count) {
    return [
      `黑 ${formatScore(count.black)} 子 / 白 ${formatScore(count.white)} 子`,
      leadTextForJudgment(positionJudgment, count.black, game.komi),
    ];
  }

  if (game.end_reason === "resign") {
    return ["终局方式：认输", "形势判断计算中"];
  }
  if (game.end_reason === "timeout") {
    return ["终局方式：超时", `结果：${game.result || "待计算"}`];
  }
  return ["终局方式：已结束", "形势判断计算中"];
}

function ownershipMarkersFor(judgment) {
  const points = judgment?.ownership_points || {};
  return [...(points.black || []), ...(points.white || [])];
}

function leadTextForJudgment(judgment, blackCount, komi = 7.5) {
  if (judgment?.lead) {
    if (!judgment.lead.color || judgment.lead.stones === 0) {
      return "双方持平";
    }
    if (judgment.source === "katago") {
      return `${colorLabel(judgment.lead.color)}预计领先 ${formatScore(judgment.lead.points)} 目`;
    }
    return `${colorLabel(judgment.lead.color)}领先 ${formatScore(judgment.lead.stones)} 子`;
  }

  if (typeof blackCount !== "number") {
    return "领先信息占位";
  }

  const diff = Math.round((blackCount - 180.5 - komi / 2) * 100) / 100;
  if (diff === 0) {
    return "双方持平";
  }

  return `${diff > 0 ? "黑棋" : "白棋"}领先 ${formatScore(Math.abs(diff))} 子`;
}

function ownershipCountsForJudgment(judgment) {
  const summaryTerritory = judgment?.ownership_summary?.territory;
  if (summaryTerritory) {
    return {
      black: summaryTerritory.black,
      white: summaryTerritory.white,
    };
  }

  return {
    black: judgment?.estimated_territory?.black,
    white: judgment?.estimated_territory?.white,
  };
}

function deadStoneCountsForJudgment(judgment) {
  const summary = judgment?.ownership_summary?.dead_stones_by_color || judgment?.ownership_summary?.dead_stones;
  if (summary) {
    return {
      black: summary.black || 0,
      white: summary.white || 0,
    };
  }

  const counts = { black: 0, white: 0 };
  const points = judgment?.dead_stone_points || {};
  [...(points.black || []), ...(points.white || [])].forEach((point) => {
    if (point?.dead_color === "black" || point?.stone_color === "black") {
      counts.black += 1;
    } else if (point?.dead_color === "white" || point?.stone_color === "white") {
      counts.white += 1;
    }
  });
  return counts;
}

function ownerDeadStoneCountFor(judgment, ownerColor) {
  return (judgment?.dead_stone_points?.[ownerColor] || []).length;
}

function katagoWinrateText(judgment) {
  const winrate = judgment?.katago_judgment?.winrate;
  if (!winrate) {
    return "KataGo 未返回胜率。";
  }
  return `胜率：黑 ${formatPercent(winrate.black_percent)} / 白 ${formatPercent(winrate.white_percent)}`;
}

function PositionPanel({ judgment, loading }) {
  const isKataGo = judgment?.source === "katago";
  const statusText = isKataGo ? "KataGo" : "本地";
  const ownership = ownershipCountsForJudgment(judgment);
  const deadByColor = deadStoneCountsForJudgment(judgment);
  const blackStones = judgment?.stones?.black;
  const whiteStones = judgment?.stones?.white;
  const deadByOwner = judgment?.ownership_summary?.dead_stones_by_owner || {};
  const blackOwnedDeadMarkers = deadByOwner.black ?? ownerDeadStoneCountFor(judgment, "black");
  const whiteOwnedDeadMarkers = deadByOwner.white ?? ownerDeadStoneCountFor(judgment, "white");
  const threshold = judgment?.ownership_summary?.display_threshold ?? judgment?.katago_judgment?.ownership_display_threshold;
  const commentary =
    judgment?.katago_judgment?.commentary ||
    judgment?.local_judgment?.commentary ||
    "后端形势判断正在准备返回结果。";
  const leadText = loading && !judgment
    ? "形势判断计算中"
    : leadTextForJudgment(judgment, undefined);
  const winrateText = katagoWinrateText(judgment);

  return (
    <div className="rounded-md border border-slate-200 bg-slate-50 px-3 py-3">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-sm font-black text-slate-800">
          形势判断
        </h3>
        <span className="text-xs font-black text-slate-500">
          {loading ? "计算中" : statusText}
        </span>
      </div>

      <div className="mt-3 rounded-md bg-white px-3 py-3">
        <span className="text-xs font-black text-slate-500">AI预计目差</span>
        <strong className="mt-1 block text-xl text-slate-900">{leadText}</strong>
        {isKataGo && (
          <span className="mt-1 block text-xs font-semibold text-slate-500">
            {winrateText}
          </span>
        )}
      </div>

      <div className="mt-2 grid grid-cols-2 gap-2">
        <OwnershipScore
          color="black"
          label="黑棋归属"
          ownership={ownership.black}
          opponentDeadMarkers={blackOwnedDeadMarkers}
          stones={blackStones}
        />
        <OwnershipScore
          color="white"
          label="白棋归属"
          ownership={ownership.white}
          opponentDeadMarkers={whiteOwnedDeadMarkers}
          stones={whiteStones}
        />
      </div>

      <p className="mt-2 text-xs font-semibold text-slate-500">
        死子判断：黑棋 {formatScore(deadByColor.black)} 子 / 白棋 {formatScore(deadByColor.white)} 子。
      </p>
      <p className="mt-1 text-xs font-semibold text-slate-500">
        {isKataGo
          ? `棋盘小方块为宽口径 ownership，透明度表示置信度${typeof threshold === "number" ? `，显示阈值 ${Math.round(threshold * 100)}%` : ""}。`
          : "本地模式使用启发式影响力估算。"}
      </p>
      <p className="mt-1 text-xs font-semibold text-slate-500">
        {commentary}
      </p>
    </div>
  );
}

function OwnershipScore({ color, label, opponentDeadMarkers, ownership, stones }) {
  return (
    <div className="rounded-md bg-white px-3 py-2">
      <span className="text-xs font-bold text-slate-500">{label}</span>
      <strong className="mt-1 block text-xl">{formatScore(ownership)} 点</strong>
      <span className="text-[11px] font-semibold text-slate-500">
        棋子 {formatScore(stones)}{opponentDeadMarkers > 0 ? ` / 对方疑似死子 ${opponentDeadMarkers}` : ""}
        {color === "white" ? " / 含贴目影响见目差" : ""}
      </span>
    </div>
  );
}

function NewGameDialog({
  busy,
  onClose,
  onModeChange,
  onSideChange,
  onStart,
  onTimeChange,
  selectedMode,
  selectedSide,
  selectedTimePreset,
}) {
  const sideOptions = [
    {
      value: "black",
      title: "先手 · 黑子",
      description: "",
      icon: <span className="stone-black block size-9 rounded-full shadow-md" />,
    },
    {
      value: "white",
      title: "后手 · 白子",
      description: "终局时贴 7.5 目",
      icon: <span className="stone-white block size-9 rounded-full" />,
    },
    {
      value: "random",
      title: "随机",
      description: "",
      icon: <RandomSideIcon />,
    },
  ];
  const clockOptions = [
    { value: "fast_10m_3x30s", title: "快速对局", detail: "10 分+3*30 秒" },
    { value: "standard_20m_3x30s", title: "标准对局", detail: "20 分+3*30 秒" },
    { value: "match_60m_5x30s", title: "标准比赛", detail: "60 分+5*30 秒" },
    { value: "none", title: "不计时", detail: "" },
  ];
  const modeOptions = [
    {
      value: "classroom",
      title: "多媒体教室",
      description: "不接入AI，黑白子都由玩家操作，用于自己研究棋局。",
    },
    {
      value: "ai_game",
      title: "与AI对弈",
      description: "接入真实AI前，先由 mock AI 随机合法落子。",
    },
    {
      value: "ai_tutor",
      title: "AI辅导",
      description: "AI 对弈期间右侧显示 AI支招，当前先 mock 随机建议。",
    },
    {
      value: "joseki_learning",
      title: "定式学习",
      description: "即将上线。",
    },
  ];
  const josekiSelected = selectedMode === "joseki_learning";

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/35 px-4">
      <section
        aria-modal="true"
        className="max-h-[calc(100vh-32px)] w-full max-w-4xl overflow-auto rounded-lg border border-black/10 bg-white px-5 py-6 shadow-xl sm:px-8"
        role="dialog"
      >
        <h2 className="text-2xl font-black text-slate-800">选择先后手</h2>

        <div className="mt-5 grid gap-3 sm:grid-cols-3">
          {sideOptions.map((option) => {
            const selected = selectedSide === option.value;
            return (
              <button
                aria-pressed={selected}
                className={[
                  "flex h-40 flex-col items-center justify-center rounded-lg border px-4 text-center transition disabled:opacity-50 sm:h-44",
                  selected
                    ? "border-blue-500 bg-blue-50 text-blue-700"
                    : "border-slate-300 bg-white text-slate-800 hover:border-blue-300",
                ].join(" ")}
                disabled={busy}
                key={option.value}
                onClick={() => onSideChange(option.value)}
                type="button"
              >
                {option.icon}
                <strong className="mt-5 block text-2xl font-black tracking-normal">
                  {option.title}
                </strong>
                <span
                  className={[
                    "mt-2 min-h-5 text-sm font-bold",
                    option.description ? "text-slate-500" : "text-transparent",
                  ].join(" ")}
                >
                  {option.description || "占位"}
                </span>
              </button>
            );
          })}
        </div>

        <h2 className="mt-7 text-2xl font-black text-slate-800">对局时钟</h2>

        <div className="mt-4 grid gap-3 sm:grid-cols-2">
          {clockOptions.map((option) => {
            const selected = selectedTimePreset === option.value;
            return (
              <button
                aria-pressed={selected}
                className={[
                  "flex h-16 items-center justify-center gap-5 rounded-lg border px-4 text-left text-lg font-black transition disabled:opacity-50",
                  selected
                    ? "border-blue-500 bg-blue-50 text-blue-700"
                    : "border-slate-200 bg-white text-slate-700 hover:border-blue-300",
                ].join(" ")}
                disabled={busy}
                key={option.value}
                onClick={() => onTimeChange(option.value)}
                type="button"
              >
                <span>{option.title}</span>
                {option.detail && (
                  <>
                    <span className="h-5 w-px bg-slate-200" />
                    <span>{option.detail}</span>
                  </>
                )}
              </button>
            );
          })}
        </div>

        <h2 className="mt-7 text-2xl font-black text-slate-800">对局类型</h2>

        <div className="mt-4 grid gap-3 sm:grid-cols-2">
          {modeOptions.map((option) => {
            const selected = selectedMode === option.value;
            return (
              <button
                aria-pressed={selected}
                className={[
                  "min-h-20 rounded-lg border px-4 py-3 text-left transition disabled:opacity-50",
                  selected
                    ? "border-blue-500 bg-blue-50 text-blue-700"
                    : "border-slate-200 bg-white text-slate-700 hover:border-blue-300",
                ].join(" ")}
                disabled={busy}
                key={option.value}
                onClick={() => onModeChange(option.value)}
                type="button"
              >
                <strong className="block text-lg font-black">{option.title}</strong>
                <span className="mt-1 block text-xs font-semibold leading-5 text-slate-500">
                  {option.description}
                </span>
              </button>
            );
          })}
        </div>

        <div className="mt-8 flex justify-end gap-3">
          <button
            className="h-12 rounded-lg bg-slate-100 px-8 text-lg font-black text-slate-700 transition hover:bg-slate-200 disabled:opacity-45"
            disabled={busy}
            onClick={onClose}
            type="button"
          >
            取消
          </button>
          <button
            className="h-12 rounded-lg bg-blue-500 px-8 text-lg font-black text-white transition hover:bg-blue-600 disabled:opacity-45"
            disabled={busy || josekiSelected}
            onClick={onStart}
            type="button"
          >
            {josekiSelected ? "即将上线" : "开始对局"}
          </button>
        </div>
      </section>
    </div>
  );
}

function RandomSideIcon() {
  return (
    <span className="relative block size-10">
      <span className="stone-black absolute left-2 top-2 block size-7 rounded-full shadow-md" />
      <span className="absolute left-0 top-5 h-0.5 w-12 -rotate-45 rounded-full bg-slate-700" />
      <span className="absolute left-0 top-5 h-0.5 w-12 -rotate-45 rounded-full bg-white/70 translate-y-1" />
    </span>
  );
}
