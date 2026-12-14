import type { ReactNode } from "react";
import { Sidebar } from "./Sidebar";
import { CreditIndicator } from "../features/credits/CreditIndicator";
import { LowCreditBanner } from "../features/usage/CompanyUsagePage";
import { useAuth } from "../lib/auth";

export function AppLayout({
  children,
  chat = false,
  showCreditIndicator = true,
  showLowCreditBanner = true,
}: {
  children: ReactNode;
  chat?: boolean;
  showCreditIndicator?: boolean;
  showLowCreditBanner?: boolean;
}) {
  const { auth } = useAuth();
  return (
    <div className="app-shell">
      <Sidebar />
      <main className={`app-main ${chat ? "app-main-chat" : ""}`}>
        {showLowCreditBanner && auth?.role === "credit_manager" && <LowCreditBanner />}
        {showCreditIndicator && <div className="flex justify-end px-5 pt-3"><CreditIndicator /></div>}
        {children}
      </main>
    </div>
  );
}
