import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { CreditToken } from "./CreditToken";

describe("credit token", () => {
  it("shows live balance states and opens the appropriate message", () => {
    const { rerender } = render(<CreditToken balance={128} loading={false} label="Available credits" role="employee" />);
    expect(screen.getByRole("status", { name: "Available credits: 128" })).toHaveClass("credit-token-sufficient");
    expect(screen.getByRole("status")).toHaveTextContent("128");
    fireEvent.click(screen.getByRole("button", { name: /Available credits: 128/ }));
    expect(screen.getByRole("dialog")).toHaveTextContent("Available credits: 128");

    rerender(<CreditToken balance={30} loading={false} label="Available credits" role="employee" />);
    expect(screen.getByRole("status", { name: "Available credits: 30" })).toHaveClass("credit-token-boundary");
    expect(screen.getByRole("dialog")).toHaveTextContent("Minimum Credit Threshold Reached (30 tokens)");

    rerender(<CreditToken balance={14} loading={false} label="Available credits" role="employee" />);
    expect(screen.getByRole("status", { name: "Available credits: 14" })).toHaveClass("credit-token-low");
    expect(screen.getByRole("dialog")).toHaveTextContent("Low Credits! Your balance is running low.");
    fireEvent.keyDown(screen.getByRole("button", { name: /Available credits: 14/ }), { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

});
