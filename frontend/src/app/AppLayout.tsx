import type { ReactNode } from "react";
import { Sidebar } from "./Sidebar";

export function AppLayout({
  children,
  chat = false,
}: {
  children: ReactNode;
  chat?: boolean;
}) {
  return (
    <div className="app-shell">
      <Sidebar />
      <main className={`app-main ${chat ? "app-main-chat" : ""}`}>
        {children}
      </main>
    </div>
  );
}
