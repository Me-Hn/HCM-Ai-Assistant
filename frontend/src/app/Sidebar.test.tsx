import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { Sidebar } from "./Sidebar";
import { SidebarProvider } from "./SidebarContext";
import type { Role } from "../lib/roles";
import { AuthProvider } from "../lib/auth";

function show(role: Role, route = "/") {
  return render(
    <MemoryRouter initialEntries={[route]}>
      <AuthProvider initialAuth={{ role }}>
        <SidebarProvider>
          <Sidebar />
        </SidebarProvider>
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe("sidebar", () => {
  it("starts collapsed, expands four links, then collapses", () => {
    show("employee");
    const group = screen.getByRole("button", { name: "AI Assistant" });
    expect(group).toHaveAttribute("aria-expanded", "false");
    expect(
      screen.queryByRole("link", { name: "My Credits" }),
    ).not.toBeInTheDocument();
    fireEvent.click(group);
    expect(group).toHaveAttribute("aria-expanded", "true");
    for (const title of ["Overview", "My Credits", "Chat", "Admin Settings"])
      expect(screen.getByRole("link", { name: title })).toBeInTheDocument();
    fireEvent.click(group);
    expect(group).toHaveAttribute("aria-expanded", "false");
  });

  it("starts expanded and highlights the direct chat route", () => {
    show("employee", "/chat");
    expect(
      screen.getByRole("button", { name: "AI Assistant" }),
    ).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("link", { name: "Chat" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it.each([
    ["employee", 4],
    ["credit_manager", 6],
    ["product_owner", 7],
  ] as const)("shows current routes for %s", (role, count) => {
    show(role, "/chat");
    expect(
      screen
        .getByRole("navigation", { name: "AI Assistant pages" })
        .querySelectorAll("a"),
    ).toHaveLength(count);
    if (role === "product_owner") {
      expect(screen.getByRole("link", { name: "Companies" })).toHaveAttribute(
        "href",
        "/companies",
      );
      expect(screen.getByRole("link", { name: "Usage" })).toHaveAttribute(
        "href",
        "/owner/usage",
      );
      expect(screen.getByRole("link", { name: "Model settings" })).toHaveAttribute(
        "href",
        "/owner/settings",
      );
      expect(
        screen.queryByRole("link", { name: "My Credits" }),
      ).not.toBeInTheDocument();
    } else {
      expect(
        screen.queryByRole("link", { name: "Companies" }),
      ).not.toBeInTheDocument();
      expect(screen.queryByRole("link", { name: "Usage" })).not.toBeInTheDocument();
      expect(screen.queryByRole("link", { name: "Model settings" })).not.toBeInTheDocument();
    }
  });

  it("shows the Admin company name for the credit manager role", () => {
    show("credit_manager", "/chat");
    expect(screen.getByText("Admin company")).toBeInTheDocument();
  });
});
