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
  it("starts collapsed, expands the available links, then collapses", () => {
    show("employee");
    const group = screen.getByRole("button", { name: "AI Assistant" });
    expect(group).toHaveAttribute("aria-expanded", "false");
    expect(
      screen.queryByRole("link", { name: "My Credits" }),
    ).not.toBeInTheDocument();
    fireEvent.click(group);
    expect(group).toHaveAttribute("aria-expanded", "true");
    for (const title of ["My Credits", "Chat", "Admin Settings"])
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
    ["employee", 3],
    ["credit_manager", 7],
    ["product_owner", 6],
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
      expect(screen.getByRole("link", { name: "Model settings" })).toHaveAttribute(
        "href",
        "/owner/settings",
      );
      expect(screen.getByRole("link", { name: "Credit History" })).toHaveAttribute("href", "/credits");
      expect(screen.getByRole("link", { name: "Manage Credits" })).toHaveAttribute("href", "/owner/credits");
    } else if (role === "credit_manager") {
      expect(screen.getByRole("link", { name: "Deactivate Employee" })).toHaveAttribute("href", "/employees/deactivate");
      expect(screen.queryByRole("link", { name: "Active Employee" })).not.toBeInTheDocument();
      expect(screen.queryByRole("link", { name: "Deactivated Employee History" })).not.toBeInTheDocument();
      for (const [name, path] of [
        ["Search Employee", "/employees/search"],
        ["Register Employee", "/employees/register"],
      ]) expect(screen.getByRole("link", { name })).toHaveAttribute("href", path);
    } else {
      expect(
        screen.queryByRole("link", { name: "Companies" }),
      ).not.toBeInTheDocument();
      expect(screen.queryByRole("link", { name: "Model settings" })).not.toBeInTheDocument();
    }
    expect(screen.queryByRole("link", { name: "Credit usage" })).not.toBeInTheDocument();
  });
});
