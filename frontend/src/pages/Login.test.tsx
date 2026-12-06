import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import LoginPage from "./Login";

const { loginMock, navigateMock } = vi.hoisted(() => ({
    loginMock: vi.fn(),
    navigateMock: vi.fn(),
}));

vi.mock("react-router-dom", () => ({
    useNavigate: () => navigateMock,
}));

vi.mock("../context/AuthContext", () => ({
    useAuth: () => ({
        login: loginMock,
        isAuthenticated: false,
        status: "unauthenticated",
    }),
}));

describe("LoginPage", () => {
    beforeEach(() => {
        loginMock.mockReset();
        navigateMock.mockReset();
    });

    it("renders a required workspace name field and passes it through trimmed", async () => {
        loginMock.mockResolvedValue(undefined);

        render(<LoginPage />);

        const workspace = screen.getByLabelText("Workspace name");
        expect(workspace.hasAttribute("required")).toBe(true);
        expect(screen.getByLabelText("Email").hasAttribute("required")).toBe(true);
        expect(screen.getByLabelText("Password").hasAttribute("required")).toBe(true);

        fireEvent.change(workspace, { target: { value: "  acme-soc  " } });
        fireEvent.change(screen.getByLabelText("Email"), { target: { value: " user@example.com " } });
        fireEvent.change(screen.getByLabelText("Password"), { target: { value: "Password123!" } });
        fireEvent.click(screen.getByRole("button", { name: /sign in/i }));

        await waitFor(() =>
            expect(loginMock).toHaveBeenCalledWith("acme-soc", "user@example.com", "Password123!"),
        );
    });

    it("shows only the generic message when authentication fails", async () => {
        loginMock.mockRejectedValue(new Error("Invalid credentials"));

        render(<LoginPage />);
        fireEvent.change(screen.getByLabelText("Workspace name"), { target: { value: "acme-soc" } });
        fireEvent.change(screen.getByLabelText("Email"), { target: { value: "user@example.com" } });
        fireEvent.change(screen.getByLabelText("Password"), { target: { value: "Password123!" } });
        fireEvent.click(screen.getByRole("button", { name: /sign in/i }));

        await waitFor(() => expect(screen.getByText("Invalid credentials")).toBeTruthy());
    });
});
