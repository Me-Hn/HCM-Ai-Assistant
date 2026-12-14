import { useEffect, useState } from "react";
import { Coins } from "lucide-react";
import { apiRequest } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import type { CompanyPool, CreditBalance } from "../../lib/types";

export const CREDIT_BALANCE_CHANGED = "hcm-credit-balance-changed";

export function CreditIndicator() {
  const { auth } = useAuth();
  const role = auth?.role;
  const identityKey = `${role}:${auth?.companyId}:${auth?.employeeId}`;
  const [result, setResult] = useState<{
    identityKey: string;
    balance: number;
  } | null>(null);
  const [loading, setLoading] = useState(true);
  const balance = result?.identityKey === identityKey ? result.balance : null;

  useEffect(() => {
    if (role !== "employee" && role !== "credit_manager") return;
    let current = true;
    let requestId = 0;
    async function refresh() {
      const id = ++requestId;
      setLoading(true);
      setResult(null);
      try {
        const value =
          role === "employee"
            ? (await apiRequest<CreditBalance>("/credits/me")).balance
            : (await apiRequest<CompanyPool[]>("/credits/pool"))[0]
                ?.credit_pool;
        if (
          current &&
          id === requestId &&
          Number.isSafeInteger(value) &&
          value >= 0
        )
          setResult({ identityKey, balance: value });
      } catch {
        if (current && id === requestId) setResult(null);
      } finally {
        if (current && id === requestId) setLoading(false);
      }
    }
    const onFocus = () => void refresh();
    window.addEventListener(CREDIT_BALANCE_CHANGED, onFocus);
    window.addEventListener("focus", onFocus);
    void refresh();
    return () => {
      current = false;
      window.removeEventListener(CREDIT_BALANCE_CHANGED, onFocus);
      window.removeEventListener("focus", onFocus);
    };
  }, [role, identityKey]);

  if (role !== "employee" && role !== "credit_manager") return null;
  const label =
    role === "credit_manager" ? "Company pool" : "Available credits";
  return (
    <span
      className="inline-flex items-center gap-2 rounded-full border border-ink/10 px-3 py-1 text-sm"
      role="status"
      aria-label={`${label}: ${loading ? "Loading" : balance === null ? "Unavailable" : balance}`}
    >
      <Coins size={16} aria-hidden="true" />
      <span>
        {label}: {loading ? "Loading…" : (balance ?? "Unavailable")}
      </span>
    </span>
  );
}
