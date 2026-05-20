import { BOARD_SIZE, LETTERS, STAR_POINTS, boardFromMoves, percent, pointKey } from "../lib/go.js";

export default function GoBoard({
  deadStones = [],
  moves = [],
  nextColor,
  onToggleDeadStone,
  onPlay,
  recommendationMarkers = [],
  selectDeadStones = false,
  setupStones = [],
  territoryMarkers = [],
  trainingMarkers = [],
  variationMarkers = [],
  disabled = false,
}) {
  const board = boardFromMoves(moves, setupStones);
  const occupied = new Map();
  board.forEach((row, y) => {
    row.forEach((color, x) => {
      if (color) {
        occupied.set(pointKey(x, y), { color, x, y });
      }
    });
  });
  const deadStoneKeys = new Set(deadStones.map((stone) => pointKey(stone.x, stone.y)));
  const researchMoveNumbers = new Map();
  const variationMoveNumbers = new Map();
  moves.forEach((move) => {
    if (move?.is_research && move.x != null && move.y != null) {
      researchMoveNumbers.set(pointKey(move.x, move.y), move.research_number);
    }
    if (move?.is_variation && move.x != null && move.y != null) {
      variationMoveNumbers.set(pointKey(move.x, move.y), move.variation_number);
    }
  });
  const lastMove = moves[moves.length - 1];
  const rows = Array.from({ length: BOARD_SIZE }, (_, index) => index);

  return (
    <section
      className="grid w-full max-w-[820px] grid-cols-[24px_minmax(0,1fr)_24px] grid-rows-[24px_minmax(0,1fr)_24px] items-center justify-items-center sm:grid-cols-[28px_minmax(0,1fr)_28px] sm:grid-rows-[28px_minmax(0,1fr)_28px]"
      aria-label="19 路围棋棋盘"
    >
      <CoordinateRow letters={LETTERS} className="col-start-2 row-start-1" />
      <CoordinateColumn rows={rows} className="col-start-1 row-start-2" />

      <div className="relative col-start-2 row-start-2 aspect-square w-full overflow-hidden rounded-lg border border-amber-950/30 bg-board shadow-board">
        <div className="absolute inset-[6%] pointer-events-none">
          {rows.map((index) => (
            <span
              className="absolute left-0 h-px w-full bg-stone-line"
              key={`h-${index}`}
              style={{ top: percent(index) }}
            />
          ))}
          {rows.map((index) => (
            <span
              className="absolute top-0 h-full w-px bg-stone-line"
              key={`v-${index}`}
              style={{ left: percent(index) }}
            />
          ))}
          {STAR_POINTS.map(([x, y]) => (
            <span
              className="absolute size-2 -translate-x-1/2 -translate-y-1/2 rounded-full bg-stone-line"
              key={`${x}-${y}`}
              style={{ left: percent(x), top: percent(y) }}
            />
          ))}
        </div>

        <div className="absolute inset-[6%]">
          {rows.map((y) =>
            rows.map((x) => {
              const key = pointKey(x, y);
              const move = occupied.get(key);
              const isLast = lastMove?.x === x && lastMove?.y === y;
              const isDeadSelected = deadStoneKeys.has(key);
              const researchMoveNumber = researchMoveNumbers.get(key);
              const variationMoveNumber = variationMoveNumbers.get(key);
              const overlayMoveNumber = researchMoveNumber ?? variationMoveNumber;
              const canClick = selectDeadStones ? Boolean(move) : !move;
              const clickLabel = selectDeadStones ? "标记死子" : "落子";

              return (
                <button
                  aria-pressed={selectDeadStones ? isDeadSelected : undefined}
                  aria-label={`${LETTERS[x]}${BOARD_SIZE - y} ${clickLabel}`}
                  className="group absolute aspect-square w-[5.55%] -translate-x-1/2 -translate-y-1/2 rounded-full focus:outline-none focus-visible:ring-2 focus-visible:ring-jade focus-visible:ring-offset-2"
                  disabled={disabled || !canClick}
                  key={key}
                  onClick={() => {
                    if (selectDeadStones) {
                      onToggleDeadStone?.(x, y);
                      return;
                    }
                    onPlay?.(x, y);
                  }}
                  style={{ left: percent(x), top: percent(y) }}
                  type="button"
                >
                  {!move && (
                    <span
                      className={[
                        "absolute inset-[8%] rounded-full opacity-0 transition group-hover:opacity-45 group-focus-visible:opacity-45",
                        nextColor === "black" ? "bg-black" : "bg-white ring-1 ring-black/25",
                      ].join(" ")}
                    />
                  )}
                  {move && (
                    <span
                      className={[
                        "absolute inset-[6%] rounded-full shadow-[0_5px_9px_rgba(0,0,0,0.28)]",
                        move.color === "black" ? "stone-black" : "stone-white",
                      ].join(" ")}
                    >
                      {isLast && (
                        overlayMoveNumber == null && (
                          <span className="absolute left-1/2 top-1/2 size-[28%] -translate-x-1/2 -translate-y-1/2 rounded-full bg-red-600 ring-1 ring-white/70" />
                        )
                      )}
                      {overlayMoveNumber != null && (
                        <span
                          className={[
                            "absolute inset-0 flex items-center justify-center text-[10px] font-black leading-none sm:text-xs",
                            move.color === "black" ? "text-white" : "text-slate-900",
                          ].join(" ")}
                        >
                          {overlayMoveNumber}
                        </span>
                      )}
                      {variationMoveNumber != null && (
                        <span className="absolute inset-[-10%] rounded-full ring-2 ring-emerald-500/80" />
                      )}
                      {isDeadSelected && (
                        <>
                          <span className="absolute inset-[-14%] rounded-full ring-2 ring-red-600" />
                          <span className="absolute left-1/2 top-1/2 h-[76%] w-0.5 -translate-x-1/2 -translate-y-1/2 rotate-45 rounded-full bg-red-600" />
                          <span className="absolute left-1/2 top-1/2 h-[76%] w-0.5 -translate-x-1/2 -translate-y-1/2 -rotate-45 rounded-full bg-red-600" />
                        </>
                      )}
                    </span>
                  )}
                </button>
              );
            }),
          )}
        </div>

        {territoryMarkers.length > 0 && (
          <div className="pointer-events-none absolute inset-[6%] z-30">
            {territoryMarkers.map((marker) => (
              <span
                className={[
                  "absolute h-2 w-2 -translate-x-1/2 -translate-y-1/2 shadow-sm sm:h-2.5 sm:w-2.5",
                  marker.color === "black"
                    ? "bg-black"
                    : "bg-white ring-1 ring-black/45",
                ].join(" ")}
                data-territory-marker="true"
                key={`${marker.color}-${marker.x}-${marker.y}-${marker.kind || "territory"}`}
                style={{
                  left: percent(marker.x),
                  opacity: territoryMarkerOpacity(marker),
                  top: percent(marker.y),
                }}
              />
            ))}
          </div>
        )}

        {recommendationMarkers.length > 0 && (
          <div className="pointer-events-none absolute inset-[6%] z-20">
            {recommendationMarkers
              .filter((marker) => !occupied.has(pointKey(marker.x, marker.y)))
              .map((marker) => (
                <span
                  className={[
                    "absolute flex aspect-square w-[5.55%] -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full text-[10px] font-black leading-none opacity-50 shadow-[0_5px_9px_rgba(0,0,0,0.22)] sm:text-xs",
                    marker.color === "white" ? "stone-white" : "stone-black",
                    marker.color === "white" ? "text-slate-900" : "text-white",
                  ].join(" ")}
                  data-recommendation-marker="true"
                  key={`${marker.color}-${marker.x}-${marker.y}-${marker.rank || 0}`}
                  style={{ left: percent(marker.x), top: percent(marker.y) }}
                >
                  {marker.rank}
                </span>
              ))}
          </div>
        )}

        {variationMarkers.length > 0 && (
          <div className="pointer-events-none absolute inset-[6%] z-[25]">
            {variationMarkers
              .filter((marker) => !occupied.has(pointKey(marker.x, marker.y)))
              .map((marker) => (
                <span
                  className={[
                    "absolute flex aspect-square w-[5.55%] -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full text-[10px] font-black leading-none opacity-75 shadow-[0_5px_11px_rgba(0,0,0,0.24)] ring-2 ring-emerald-400/80 sm:text-xs",
                    marker.color === "white" ? "stone-white text-slate-900" : "stone-black text-white",
                  ].join(" ")}
                  data-variation-marker="true"
                  key={`${marker.color}-${marker.x}-${marker.y}-${marker.rank || 0}`}
                  style={{ left: percent(marker.x), top: percent(marker.y) }}
                >
                  {marker.rank}
                </span>
              ))}
          </div>
        )}

        {trainingMarkers.length > 0 && (
          <div className="pointer-events-none absolute inset-[6%] z-40">
            {trainingMarkers.map((marker) => (
              <span
                className={[
                  "absolute -translate-x-1/2 rounded px-1.5 py-0.5 text-[10px] font-black leading-none shadow-sm ring-1 sm:text-xs",
                  trainingMarkerClass(marker.tone),
                ].join(" ")}
                data-training-marker="true"
                key={`${marker.label}-${marker.x}-${marker.y}`}
                style={{
                  left: percent(marker.x),
                  top: percent(marker.y),
                  transform: `translate(-50%, calc(-130% + ${marker.offsetY || 0}px))`,
                }}
              >
                {marker.label}
              </span>
            ))}
          </div>
        )}
      </div>

      <CoordinateColumn rows={rows} className="col-start-3 row-start-2" />
      <CoordinateRow letters={LETTERS} className="col-start-2 row-start-3" />
    </section>
  );
}

function trainingMarkerClass(tone) {
  if (tone === "best") {
    return "bg-emerald-50 text-emerald-700 ring-emerald-300";
  }
  if (tone === "actual") {
    return "bg-slate-100 text-slate-700 ring-slate-300";
  }
  if (tone === "mixed") {
    return "bg-jade text-white ring-jade";
  }
  return "bg-blue-50 text-blue-700 ring-blue-300";
}

function territoryMarkerOpacity(marker) {
  const value = typeof marker.opacity === "number"
    ? marker.opacity
    : typeof marker.confidence === "number"
      ? 0.18 + marker.confidence * 0.74
      : 0.8;
  return Math.max(0.25, Math.min(0.95, value));
}

function CoordinateRow({ className, letters }) {
  return (
    <div className={`relative h-full w-full text-[11px] font-bold text-amber-950/75 ${className}`}>
      <div className="absolute inset-y-0 left-[6%] right-[6%]">
        {letters.map((letter, index) => (
          <span
            className="absolute left-0 top-1/2 -translate-x-1/2 -translate-y-1/2"
            key={letter}
            style={{ left: percent(index) }}
          >
            {letter}
          </span>
        ))}
      </div>
    </div>
  );
}

function CoordinateColumn({ className, rows }) {
  return (
    <div className={`relative h-full w-full text-[11px] font-bold text-amber-950/75 ${className}`}>
      <div className="absolute bottom-[6%] left-0 right-0 top-[6%]">
        {rows.map((row) => (
          <span
            className="absolute left-1/2 top-0 -translate-x-1/2 -translate-y-1/2"
            key={row}
            style={{ top: percent(row) }}
          >
            {BOARD_SIZE - row}
          </span>
        ))}
      </div>
    </div>
  );
}
