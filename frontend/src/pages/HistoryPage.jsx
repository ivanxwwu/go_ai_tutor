import { colorLabel, movePointLabel } from "../lib/go.js";

export default function HistoryPage({ controller }) {
  const { error, game, loading } = controller;
  const moves = game?.moves || [];

  return (
    <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
      <section className="rounded-lg border border-black/10 bg-white shadow-sm">
        <div className="border-b border-black/10 px-4 py-4 sm:px-5">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <h2 className="text-xl font-black">后端记录</h2>
              <p className="mt-1 text-sm font-semibold text-slate-500">
                棋局 ID：{game?.id || "-"}
              </p>
            </div>
            <div className="rounded-md bg-slate-100 px-3 py-2 text-sm font-black text-slate-700">
              {moves.length} 手
            </div>
          </div>
        </div>

        {loading && (
          <div className="px-5 py-8 text-sm font-semibold text-slate-500">加载中</div>
        )}
        {error && (
          <div className="px-5 py-8 text-sm font-semibold text-red-700">{error}</div>
        )}
        {!loading && !error && moves.length === 0 && (
          <div className="px-5 py-8 text-sm font-semibold text-slate-500">暂无落子记录</div>
        )}

        {moves.length > 0 && (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
              <thead className="bg-slate-50 text-xs font-black uppercase tracking-[0.12em] text-slate-500">
                <tr>
                  <th className="px-4 py-3">手数</th>
                  <th className="px-4 py-3">颜色</th>
                  <th className="px-4 py-3">坐标</th>
                  <th className="px-4 py-3">AI 状态</th>
                  <th className="px-4 py-3">后端返回</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {moves.map((move) => (
                  <tr className="align-top" key={move.number}>
                    <td className="px-4 py-3 font-black">{move.number}</td>
                    <td className="px-4 py-3 font-bold">{colorLabel(move.color)}</td>
                    <td className="px-4 py-3 font-bold">{movePointLabel(move)}</td>
                    <td className="px-4 py-3">
                      <span className="rounded-full bg-jade/10 px-2.5 py-1 text-xs font-black text-jade">
                        {move.ai_interaction?.provider || "mock"}
                      </span>
                    </td>
                    <td className="max-w-xl px-4 py-3 font-semibold leading-6 text-slate-600">
                      {move.ai_interaction?.commentary || "-"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </main>
  );
}
