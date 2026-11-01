import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { expect, it, vi, beforeEach } from "vitest";
const mocks = vi.hoisted(() => ({
  getSession: vi.fn(),
  subscribe: vi.fn(),
  signIn: vi.fn(),
  signUp: vi.fn(),
  reset: vi.fn(),
  update: vi.fn(),
}));
vi.mock("@/lib/supabase/client", () => ({
  browserAuth: () => ({
    auth: {
      getSession: mocks.getSession,
      onAuthStateChange: mocks.subscribe,
      signInWithPassword: mocks.signIn,
      signUp: mocks.signUp,
      resetPasswordForEmail: mocks.reset,
      updateUser: mocks.update,
    },
  }),
}));
vi.mock("@/components/workspace", () => ({
  Workspace: ({ user }: { user: { id: string } }) => {
    const [privateDraft, setDraft] = useState("");
    return (
      <div>
        Workspace {user.id}
        <input
          aria-label="Private draft"
          value={privateDraft}
          onChange={(event) => setDraft(event.target.value)}
        />
      </div>
    );
  },
}));
import { Application } from "@/components/application";
const config = {
  supabaseUrl: "https://project.supabase.co",
  supabaseKey: "public-test",
  apiUrl: "https://api.example.com",
  appUrl: "http://localhost:3000",
};
let authEvent: (event: string, session: unknown) => void;
beforeEach(() => {
  window.history.replaceState(null, "", "/");
  mocks.getSession.mockResolvedValue({ data: { session: null } });
  mocks.subscribe.mockImplementation((callback) => {
    authEvent = callback;
    return { data: { subscription: { unsubscribe: vi.fn() } } };
  });
  mocks.signIn.mockResolvedValue({ error: null });
  mocks.signUp.mockResolvedValue({ data: { session: null }, error: null });
  mocks.reset.mockResolvedValue({ error: null });
  mocks.update.mockResolvedValue({ error: null });
});
it("shows a real missing-configuration state without fixture documents", () => {
  render(
    <Application
      settings={{ config: null, missing: ["NEXT_PUBLIC_SUPABASE_URL"] }}
    />,
  );
  expect(screen.getByText("Connect your workspace")).toBeInTheDocument();
  expect(screen.getByText("NEXT_PUBLIC_SUPABASE_URL")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Send question" })).toBeNull();
});
it("submits login to Supabase and renders safe authentication failures", async () => {
  mocks.signIn.mockResolvedValue({
    error: { message: "SECRET_PROVIDER_DETAIL" },
  });
  render(<Application settings={{ config, missing: [] }} />);
  await userEvent.type(
    await screen.findByLabelText("Email address"),
    "user@example.com",
  );
  await userEvent.type(screen.getByLabelText("Password"), "incorrect");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(mocks.signIn).toHaveBeenCalledWith({
    email: "user@example.com",
    password: "incorrect",
  });
  expect(await screen.findByRole("alert")).not.toHaveTextContent(
    "SECRET_PROVIDER_DETAIL",
  );
});
it("registers with an allowlisted callback and offers email verification", async () => {
  render(<Application settings={{ config, missing: [] }} />);
  await userEvent.click(
    await screen.findByRole("button", { name: "Create an account" }),
  );
  await userEvent.type(
    screen.getByLabelText("Email address"),
    "user@example.com",
  );
  await userEvent.type(screen.getByLabelText("Password"), "strongpass123");
  await userEvent.click(screen.getByRole("button", { name: "Create account" }));
  expect(mocks.signUp).toHaveBeenCalledWith(
    expect.objectContaining({
      options: { emailRedirectTo: "http://localhost:3000/auth/callback" },
    }),
  );
  expect(await screen.findByRole("status")).toHaveTextContent(
    "Check your email",
  );
});
it("sends recovery without revealing account existence", async () => {
  render(<Application settings={{ config, missing: [] }} />);
  await userEvent.click(
    await screen.findByRole("button", { name: "Forgot password?" }),
  );
  await userEvent.type(
    screen.getByLabelText("Email address"),
    "user@example.com",
  );
  await userEvent.click(
    screen.getByRole("button", { name: "Send reset link" }),
  );
  expect(await screen.findByRole("status")).toHaveTextContent(
    "If an account exists",
  );
  expect(
    new URL(mocks.reset.mock.calls[0][1].redirectTo).searchParams.get("next"),
  ).toBe("/?recovery=1");
});
it("unmounts private workspace state on account change and logout", async () => {
  const { act } = await import("@testing-library/react");
  render(<Application settings={{ config, missing: [] }} />);
  await screen.findByText("Welcome back");
  await act(async () =>
    authEvent("SIGNED_IN", { user: { id: "A" }, access_token: "a" }),
  );
  await userEvent.type(
    screen.getByLabelText("Private draft"),
    "private from A",
  );
  await act(async () =>
    authEvent("SIGNED_IN", { user: { id: "B" }, access_token: "b" }),
  );
  expect(screen.getByLabelText("Private draft")).toHaveValue("");
  await act(async () => authEvent("SIGNED_OUT", null));
  expect(screen.queryByLabelText("Private draft")).toBeNull();
});
it("keeps a persisted recovery session on password update before opening the workspace", async () => {
  window.history.replaceState(null, "", "/?recovery=1");
  mocks.getSession.mockResolvedValue({
    data: { session: { user: { id: "A" }, access_token: "a" } },
  });
  render(<Application settings={{ config, missing: [] }} />);
  expect(await screen.findByText("Choose a new password")).toBeInTheDocument();
  expect(screen.queryByLabelText("Private draft")).toBeNull();
  await userEvent.type(screen.getByLabelText("Password"), "newstrongpass123");
  await userEvent.click(screen.getByRole("button", { name: "Update password" }));
  expect(mocks.update).toHaveBeenCalledWith({ password: "newstrongpass123" });
  expect(await screen.findByLabelText("Private draft")).toBeInTheDocument();
  expect(window.location.search).toBe("");
});
it("shows callback failure safely on the initial sign-in screen", async () => {
  window.history.replaceState(null, "", "/?auth_error=1");
  render(<Application settings={{ config, missing: [] }} />);
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "This sign-in link expired or could not be verified",
  );
});

it("does not replace a newer auth event with a stale initial session result", async () => {
  let resolveInitial!: (value: unknown) => void;
  mocks.getSession.mockReturnValue(new Promise((resolve) => { resolveInitial = resolve; }));
  render(<Application settings={{ config, missing: [] }} />);
  await act(async () => { authEvent("SIGNED_IN", { user: { id: "B" }, access_token: "fixture-b" }); });
  expect(await screen.findByText("Workspace B")).toBeInTheDocument();
  await act(async () => { resolveInitial({ data: { session: { user: { id: "A" }, access_token: "fixture-a" } } }); });
  expect(screen.getByText("Workspace B")).toBeInTheDocument();
  expect(screen.queryByText("Workspace A")).not.toBeInTheDocument();
});

it("clears conversation location on account switches and logout while preserving other URL state", async () => {
  const id = "12dd4c1f-5c15-4842-b083-a0183a0fe346";
  mocks.getSession.mockResolvedValue({ data: { session: { user: { id: "A" }, access_token: "fixture-a" } } });
  render(<Application settings={{ config, missing: [] }} />);
  await screen.findByText("Workspace A");
  window.history.replaceState(null, "", `/?view=notes&conversation=${id}#sources`);
  await act(async () => { authEvent("SIGNED_IN", { user: { id: "B" }, access_token: "fixture-b" }); });
  expect(window.location.search).toBe("?view=notes");
  expect(window.location.hash).toBe("#sources");
  window.history.replaceState(null, "", `/?conversation=${id}#sources`);
  await act(async () => { authEvent("SIGNED_OUT", null); });
  expect(window.location.search).toBe("");
  expect(window.location.hash).toBe("#sources");
});
