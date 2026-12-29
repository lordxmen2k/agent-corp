import React from "react";
import { NavLink, Outlet } from "react-router-dom";

const NAV = [
  { to: "/work", label: "Work", icon: "✦" },
  { to: "/new", label: "New job", icon: "◇" },
  { to: "/team", label: "Team", icon: "◆" },
  { to: "/schedules", label: "Schedules", icon: "↻" },
  { to: "/connections", label: "Connections", icon: "◈" },
  { to: "/company", label: "Company", icon: "▣" },
  { to: "/operator", label: "Operator", icon: "◎" },
  { to: "/settings", label: "Settings", icon: "○" },
];

export function Layout() {
  return (
    <div className="v2-scope h-full flex bg-[var(--bg)] text-text font-sans">
      <aside className="w-56 border-r border-[var(--border)] bg-bg-elev flex flex-col py-5 px-3 gap-1">
        <div className="px-2 mb-4">
          <div className="text-xs uppercase tracking-widest text-text-muted">Agent Corp</div>
          <div className="text-base font-semibold mt-0.5">One interface</div>
        </div>
        {NAV.map((n) => (
          <NavLink
            key={n.to}
            to={n.to}
            end={n.to === "/"}
            className={({ isActive }) =>
              [
                "flex items-center gap-3 px-3 py-2 rounded-md text-sm transition-colors",
                isActive ? "bg-accent-soft text-accent" : "text-text-muted hover:text-text hover:bg-card",
              ].join(" ")
            }
          >
            <span className="text-accent w-4 text-center">{n.icon}</span>
            {n.label}
          </NavLink>
        ))}
        <div className="mt-auto px-2 text-[11px] text-text-dim leading-snug">
          Inspired by the visual language of x.ai/spacexsi. Geist Sans + Geist Mono.
        </div>
      </aside>
      <main className="flex-1 overflow-hidden">
        <Outlet />
      </main>
    </div>
  );
}