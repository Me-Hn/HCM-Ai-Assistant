import { Navigate, Route, Routes } from "react-router-dom";
import { AppLayout } from "./AppLayout";
import { SidebarProvider } from "./SidebarContext";
import { allowedPages, pageTitles, type PagePath } from "../lib/roles";
import { useAuth } from "../lib/auth";
import { RoleSelectionPage } from "../features/roles/RoleSelectionPage";
import { ChatPage } from "../features/chat/ChatPage";
import { CreditsPage } from "../features/credits/CreditsPage";
import { CompaniesPage } from "../features/companies/CompaniesPage";
import { OverviewPage } from "../features/overview/OverviewPage";
import { PoliciesPage } from "../features/policies/PoliciesPage";
import { SettingsPage } from "../features/settings/SettingsPage";

const pages = {
  "/overview": <OverviewPage />,
  "/companies": <CompaniesPage />,
  "/credits": <CreditsPage />,
  "/policies": <PoliciesPage />,
  "/chat": <ChatPage />,
  "/settings": <SettingsPage />,
};

export function App() {
  const { auth } = useAuth();
  return (
    <SidebarProvider>
      <Routes>
        <Route path="/" element={<RoleSelectionPage />} />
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
                    pages[path]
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
