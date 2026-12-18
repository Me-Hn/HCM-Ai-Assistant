import { Navigate, Route, Routes } from "react-router-dom";
import { AppLayout } from "./AppLayout";
import { SidebarProvider } from "./SidebarContext";
import { allowedPages, pageTitles, type PagePath } from "../lib/roles";
import { useAuth } from "../lib/auth";
import { RoleSelectionPage } from "../features/roles/RoleSelectionPage";
import { ChatPage } from "../features/chat/ChatPage";
import { CreditsPage } from "../features/credits/CreditsPage";
import { CompaniesPage } from "../features/companies/CompaniesPage";
import { PoliciesPage } from "../features/policies/PoliciesPage";
import { SettingsPage } from "../features/settings/SettingsPage";
import { CompanyModelsPage } from "../features/models/CompanyModelsPage";
import { OwnerCreditsPage } from "../features/credits/OwnerCreditsPage";
import { OwnerManageCreditsPage } from "../features/credits/OwnerManageCreditsPage";
import { EmployeeManagementPage } from "../features/credits/EmployeeManagementPage";

const pages = {
  "/companies": <CompaniesPage />,
  "/credits": <CreditsPage />,
  "/employees/search": <EmployeeManagementPage mode="search" />,
  "/employees/register": <EmployeeManagementPage mode="register" />,
  "/employees/deactivate": <EmployeeManagementPage mode="deactivate" />,
  "/policies": <PoliciesPage />,
  "/chat": <ChatPage />,
  "/settings": <SettingsPage />,
  "/owner/credits": <OwnerManageCreditsPage />,
  "/owner/settings": <CompanyModelsPage />,
};

export function App() {
  const { auth } = useAuth();
  return (
    <SidebarProvider>
      <Routes>
        <Route path="/" element={<RoleSelectionPage />} />
        <Route path="/insights" element={<Navigate to="/chat" replace />} />
        <Route path="/usage" element={<Navigate to="/chat" replace />} />
        <Route path="/employees/activate" element={<Navigate to="/employees/deactivate" replace />} />
        <Route path="/employees/history" element={<Navigate to="/employees/deactivate" replace />} />
        <Route path="/owner/usage" element={<Navigate to="/chat" replace />} />
        {(Object.keys(pageTitles) as PagePath[]).map((path) => (
          <Route
            key={path}
            path={path}
            element={
              !auth ? (
                <Navigate to="/" replace />
              ) : (
                <AppLayout chat={path === "/chat"}>
                  {allowedPages[auth.role].includes(path) ? (
                    path === "/credits" && auth.role === "product_owner" ? <OwnerCreditsPage /> : pages[path]
                  ) : (
                    <AccessDenied />
                  )}
                </AppLayout>
              )
            }
          />
        ))}
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </SidebarProvider>
  );
}

function AccessDenied() {
  const { clear } = useAuth();
  return (
    <div className="mx-auto max-w-lg py-20">
      <h1 className="page-heading">You do not have access to this page</h1>
      <p className="mb-6 text-ink-muted">
        Choose a role with access to continue.
      </p>
      <button
        type="button"
        className="app-button"
        onClick={() => {
          clear();
          window.location.assign("/");
        }}
      >
        Switch role
      </button>
    </div>
  );
}
