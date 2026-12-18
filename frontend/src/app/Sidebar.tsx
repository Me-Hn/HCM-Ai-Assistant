import { useEffect, useRef, useState } from "react";
import {
  ChevronDown,
  Coins,
  FileText,
  Menu,
  MessageCircle,
  Settings,
  Sparkles,
  UserPlus,
  UserSearch,
  UserX,
  X,
} from "lucide-react";
import { Link, NavLink } from "react-router-dom";
import { useAuth } from "../lib/auth";
import { allowedPages, roleLabels, type PagePath } from "../lib/roles";
import { useSidebar } from "./SidebarContext";

const items = [
  { path: "/companies", title: "Companies", Icon: Coins },
  { path: "/owner/credits", title: "Manage Credits", Icon: Coins },
  { path: "/owner/settings", title: "Model settings", Icon: Settings },
  { path: "/credits", title: "My Credits", Icon: Coins },
  { path: "/employees/search", title: "Search Employee", Icon: UserSearch },
  { path: "/employees/register", title: "Register Employee", Icon: UserPlus },
  { path: "/employees/deactivate", title: "Deactivate Employee", Icon: UserX },
  { path: "/policies", title: "Policies", Icon: FileText },
  { path: "/chat", title: "Chat", Icon: MessageCircle },
  { path: "/settings", title: "Admin Settings", Icon: Settings },
] as const;

export function Sidebar() {
  const { auth, clear } = useAuth();
  const { expanded, setExpanded } = useSidebar();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [mobile, setMobile] = useState(
    () => !!window.matchMedia?.("(max-width: 767px)").matches,
  );
  const asideRef = useRef<HTMLElement>(null);

  useEffect(() => {
    asideRef.current?.toggleAttribute("inert", mobile && !drawerOpen);
  }, [mobile, drawerOpen]);

  useEffect(() => {
    const media = window.matchMedia?.("(max-width: 767px)");
    if (!media) return;
    const update = () => setMobile(media.matches);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);


  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setExpanded(false);
        setDrawerOpen(false);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [setExpanded]);

  if (!auth) return null;
  const role = auth.role;

  return (
    <>
      <div className="mobile-bar">
        <button
          type="button"
          aria-label="Open menu"
          onClick={() => setDrawerOpen(true)}
        >
          <Menu size={22} />
        </button>
        <span>AI Assistant</span>
      </div>
      {drawerOpen && (
        <button
          type="button"
          aria-label="Close menu"
          className="drawer-backdrop"
          onClick={() => setDrawerOpen(false)}
        />
      )}
      <aside
        ref={asideRef}
        className={`sidebar ${drawerOpen ? "sidebar-open" : ""}`}
        aria-label="Sidebar"
        aria-hidden={mobile && !drawerOpen}
      >
        <div className="sidebar-top">
          <div className="sidebar-brand">
            <Sparkles size={22} strokeWidth={1.75} /> HCM AI
          </div>
          <button
            type="button"
            className="drawer-close"
            aria-label="Close menu"
            onClick={() => setDrawerOpen(false)}
          >
            <X size={20} />
          </button>
        </div>
        <button
          type="button"
          className="sidebar-group"
          aria-expanded={expanded}
          aria-controls="assistant-subtabs"
          onClick={() => setExpanded(!expanded)}
        >
          <Sparkles size={20} strokeWidth={1.75} />
          <span>AI Assistant</span>
          <ChevronDown
            className={`chevron ${expanded ? "chevron-open" : ""}`}
            size={17}
          />
        </button>
        <div className={`subnav-wrap ${expanded ? "subnav-expanded" : ""}`}>
          <nav
            id="assistant-subtabs"
            aria-label="AI Assistant pages"
            aria-hidden={!expanded}
            className="subnav"
          >
            {items
              .filter((item) =>
                allowedPages[role].includes(item.path as PagePath),
              )
              .map(({ path, title, Icon }) => (
                <NavLink
                  key={path}
                  to={path}
                  tabIndex={expanded ? 0 : -1}
                  className={({ isActive }) =>
                    `sidebar-link ${isActive ? "sidebar-link-active" : ""}`
                  }
                  onClick={() => setDrawerOpen(false)}
                >
                  <Icon size={20} strokeWidth={1.75} />
                  <span>{path === "/credits" && role === "product_owner" ? "Credit History" : title}</span>
                </NavLink>
              ))}
          </nav>
        </div>
        <div className="sidebar-footer">
          <span className="sidebar-role">{roleLabels[role]}</span>
          <span>Company: {auth?.companyName || auth?.companyId || "—"}</span>
          <span>Employee: {auth?.employeeName || auth?.employeeId || "—"}</span>
          <Link
            to="/"
            onClick={() => {
              clear();
              setDrawerOpen(false);
            }}
          >
            Switch role
          </Link>
        </div>
      </aside>
    </>
  );
}
