import { useCallback, useEffect, useState } from "react";
import { apiRequest, ApiError } from "../../lib/api";
import type { Role } from "../../lib/roles";
import type { CompanyEmployee } from "../../lib/types";

export type CreditsData = {
  employees?: CompanyEmployee[];
};

export function useCredits(role: Role) {
  const [data, setData] = useState<CreditsData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);

  const reload = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      if (role === "credit_manager") {
        const employees = await apiRequest<CompanyEmployee[]>("/company/employees");
        setData({ employees });
      } else {
        setData({});
      }
    } catch (failure) {
      setError(
        failure instanceof ApiError
          ? failure
          : new ApiError(0, "Credits could not be loaded."),
      );
    } finally {
      setLoading(false);
    }
  }, [role]);

  useEffect(() => {
    void reload();
  }, [reload]);
  return { data, loading, error, reload };
}
