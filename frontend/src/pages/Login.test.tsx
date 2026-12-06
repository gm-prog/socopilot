import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import LoginPage from "./Login";

const login = vi.fn();
const navigate = vi.fn();
vi.mock("../context/AuthContext", () => ({ useAuth: () => ({ login, isAuthenticated: false, status: "unauthenticated" }) }));
vi.mock("react-router-dom", () => ({ useNavigate: () => navigate }));

describe("workspace login", () => {
  beforeEach(() => { login.mockReset(); navigate.mockReset(); });
  it("requires a workspace and passes its exact spelling and whitespace", async () => {
    login.mockResolvedValue(undefined);
    render(<LoginPage />);
    const workspace = screen.getByLabelText("Workspace name") as HTMLInputElement;
    expect(workspace.required).toBe(true);
    expect(screen.getByText("Exact workspace name supplied by your administrator")).toBeTruthy();
    fireEvent.change(workspace, { target: { value: " Team A " } });
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "user@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "password-a" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign In" }));
    await waitFor(() => expect(login).toHaveBeenCalledWith(" Team A ", "user@example.com", "password-a"));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith("/alerts", { replace: true }));
  });
  it("hides raw login errors", async () => {
    login.mockRejectedValue(new Error("sensitive internal failure"));
    render(<LoginPage />);
    fireEvent.change(screen.getByLabelText("Workspace name"), { target: { value: "Team" } });
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "user@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "password-a" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign In" }));
    expect(await screen.findByText("Unable to sign in. Check your credentials and try again.")).toBeTruthy();
    expect(screen.queryByText("sensitive internal failure")).toBeNull();
  });
});
