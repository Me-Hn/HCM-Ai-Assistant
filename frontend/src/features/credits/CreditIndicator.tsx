import { useEffect, useState } from "react";
import { apiRequest } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import type { CompanyPool, CreditBalance } from "../../lib/types";
import { CreditToken } from "./CreditToken";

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
    if (!role) return;
    let current = true;
    let requestId = 0;
    async function refresh() {
      const id = ++requestId;
      setLoading(true);
      setResult(null);
      try {
        const value = role === "employee"
          ? (await apiRequest<CreditBalance>("/credits/me")).balance
          : role === "credit_manager"
            ? (await apiRequest<CompanyPool[]>("/credits/pool"))[0]?.credit_pool
            : (await apiRequest<CompanyPool[]>("/credits/pool")).reduce(
                (total, company) => total + company.credit_pool,
                0,
              );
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

  if (!role) return null;
  const label = role === "employee" ? "Available credits" : role === "credit_manager" ? "Company pool" : "Company pools";
  return <CreditToken balance={balance} loading={loading} label={label} role={role} />;
}
