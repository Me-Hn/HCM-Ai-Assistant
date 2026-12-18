import { useEffect, useId, useRef, useState } from "react";
import { AlertTriangle } from "lucide-react";
import type { Role } from "../../lib/roles";
import "./credit-token.css";

const MINIMUM_CREDITS = 30;

export function CreditToken({
  balance,
  loading,
  label,
  role,
}: {
  balance: number | null;
  loading: boolean;
  label: string;
  role: Role;
}) {
  const [open, setOpen] = useState(false);
  const [vibrating, setVibrating] = useState(false);
  const timer = useRef<number | null>(null);
  const frame = useRef<number | null>(null);
  const popoverId = useId();
  const state =
    loading || balance === null
      ? "unknown"
      : balance > MINIMUM_CREDITS
        ? "sufficient"
        : balance === MINIMUM_CREDITS
          ? "boundary"
          : "low";
  const balanceText = loading ? "Loading" : balance === null ? "Unavailable" : String(balance);
  const message =
    state === "sufficient"
      ? `${label}: ${balance}`
      : state === "boundary"
        ? `Minimum Credit Threshold Reached (${MINIMUM_CREDITS} tokens)`
        : state === "low"
          ? role === "product_owner"
            ? "Company pools are running low. Assign more credits to companies."
            : "Low Credits! Your balance is running low. Please contact your administrator to recharge."
          : loading
            ? "Loading current credits…"
            : "Credit balance is unavailable. Please try again.";

  useEffect(() => () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    if (frame.current !== null) window.cancelAnimationFrame(frame.current);
  }, []);

  function toggle() {
    setOpen((current) => !current);
    setVibrating(false);
    if (frame.current !== null) window.cancelAnimationFrame(frame.current);
    frame.current = window.requestAnimationFrame(() => setVibrating(true));
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setVibrating(false), 480);
  }

  return (
    <div
      className={`credit-token-card credit-token-${state} ${vibrating ? "credit-token-vibrating" : ""}`}
      role="status"
      aria-label={`${label}: ${balanceText}`}
      aria-live="polite"
    >
      <button
        type="button"
        className="credit-token-button"
        aria-label={`${label}: ${balanceText}. ${open ? "Hide" : "Show"} details`}
        aria-expanded={open}
        aria-controls={popoverId}
        onClick={toggle}
        onKeyDown={(event) => {
          if (event.key === "Escape") setOpen(false);
        }}
      >
        <span className="credit-token-rim" aria-hidden="true">
          <span className="credit-token-faceplate">
            {state === "sufficient" ? (
              <span className="credit-token-robot">
                <span className="credit-token-eyes"><i /><i /></span>
                <span className="credit-token-smile" />
              </span>
            ) : state === "boundary" || state === "low" ? (
              <AlertTriangle className="credit-token-warning" size={18} strokeWidth={2.4} />
            ) : null}
            <strong className="credit-token-number">{balance ?? (loading ? "…" : "—")}</strong>
          </span>
        </span>
      </button>
      {open && (
        <div id={popoverId} className="credit-token-popover" role="dialog" aria-label="Credit details">
          {message}
        </div>
      )}
    </div>
  );
}
