import { NavLink, Route, Routes } from "react-router-dom";
import TutorPage from "./pages/TutorPage.jsx";
import HistoryPage from "./pages/HistoryPage.jsx";
import { useGameController } from "./hooks/useGameController.js";

function navClass({ isActive }) {
  return [
    "rounded-md px-3 py-2 text-sm font-semibold transition",
    isActive
      ? "bg-ink text-white shadow-sm"
      : "text-slate-600 hover:bg-white hover:text-ink",
  ].join(" ");
}

export default function App() {
  const controller = useGameController();

  return (
    <div className="min-h-screen bg-[#f5f1e8] text-ink">
      <header className="border-b border-black/10 bg-white/70 backdrop-blur">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-4 py-3 sm:px-6">
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.18em] text-jade">
              Go AI Tutor
            </p>
            <h1 className="text-xl font-black tracking-normal">围棋 AI 辅导</h1>
          </div>
          <nav className="flex rounded-lg bg-slate-100 p-1">
            <NavLink className={navClass} to="/" end>
              对弈
            </NavLink>
            <NavLink className={navClass} to="/history">
              记录
            </NavLink>
          </nav>
        </div>
      </header>

      <Routes>
        <Route path="/" element={<TutorPage controller={controller} />} />
        <Route path="/history" element={<HistoryPage controller={controller} />} />
      </Routes>
    </div>
  );
}

