import { test, expect } from "@playwright/test";
import fs from "node:fs/promises";
const user = {
  id: "66666666-6666-4666-8666-666666666666",
  aud: "authenticated",
  role: "authenticated",
  email: "browser-fixture@example.invalid",
  app_metadata: { provider: "email", providers: ["email"] },
  user_metadata: {},
  created_at: "2026-10-28T10:00:00Z",
};
async function authenticate(context) {
  const expires = Math.floor(Date.now() / 1000) + 3600;
  const token = `${Buffer.from(JSON.stringify({ alg: "HS256", typ: "JWT" })).toString("base64url")}.${Buffer.from(JSON.stringify({ sub: user.id, aud: "authenticated", exp: expires })).toString("base64url")}.browser-fixture-signature`;
  const session = {
    access_token: token,
    refresh_token: "browser-fixture-refresh",
    expires_at: expires,
    expires_in: 3600,
    token_type: "bearer",
    user,
  };
  await context.addCookies([
    {
      name: "sb-127-auth-token",
      value: `base64-${Buffer.from(JSON.stringify(session)).toString("base64url")}`,
      domain: "127.0.0.1",
      path: "/",
      sameSite: "Lax",
      secure: false,
    },
  ]);
}
test("desktop three panes, keyboard question, cited original page and signed refresh", async ({
  page,
  context,
}) => {
  await authenticate(context);
  await page.setViewportSize({ width: 1440, height: 960 });
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "A new perspective" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Chats", exact: true }).click();
  await page
    .getByRole("button", { name: "Browser fixture conversation", exact: true })
    .click();
  await page
    .getByLabel("Ask about your documents")
    .fill("Show the third page (browser fixture)");
  await page.getByLabel("Ask about your documents").press("Enter");
  await page
    .getByRole("button", { name: /Open Browser fixture.*page 3/ })
    .click();
  await expect(
    page.getByRole("img", { name: /Original PDF page 3/ }),
  ).toBeVisible();
  await expect(page.getByLabel("PDF page number")).toHaveValue("3");
  await expect(page).toHaveURL(/conversation=22222222-2222-4222-8222-222222222222/);
  await page.reload();
  await expect(page.getByRole("heading", { name: "Browser fixture conversation" })).toBeVisible();
  await page.getByRole("button", { name: /Open Browser fixture.*page 3/ }).first().click();
  await expect(page.getByRole("img", { name: /Original PDF page 3/ })).toBeVisible();
  await page.getByRole("button", { name: "Refresh source" }).click();
  await expect(
    page.getByRole("img", { name: /Original PDF page 3/ }),
  ).toBeVisible();
  await expect(page.getByLabel("PDF page number")).toHaveValue("3");
  await expect(
    page.getByRole("complementary", { name: "Document library" }),
  ).toBeVisible();
  await fs.mkdir(".local/browser-evidence", { recursive: true });
  await page.screenshot({
    path: ".local/browser-evidence/desktop-workspace.png",
    fullPage: true,
  });
  await page.getByRole("button", { name: "Use dark theme" }).click();
  await page.mouse.move(0, 0);
  await expect(
    page.getByRole("button", { name: "Upload PDF", exact: true }),
  ).toHaveCSS("background-color", "rgb(165, 180, 252)");
  await expect(page.getByRole("button", { name: "Use light theme" })).toHaveCSS(
    "color",
    "rgb(241, 245, 249)",
  );
  await page.screenshot({
    path: ".local/browser-evidence/desktop-workspace-dark.png",
    fullPage: true,
  });
  expect(errors).toEqual([]);
});
test("mobile panels stay in viewport and citation returns to chat", async ({
  page,
  context,
}) => {
  await authenticate(context);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await page.getByRole("button", { name: "Library", exact: true }).click();
  await page.getByRole("button", { name: "Chats", exact: true }).click();
  await page
    .getByRole("button", { name: "Browser fixture conversation", exact: true })
    .click();
  const source = page.getByRole("button", {
    name: /Open Browser fixture.*page 3/,
  });
  if (!(await source.count())) {
    await page
      .getByLabel("Ask about your documents")
      .fill("Show a fixture source");
    await page.getByLabel("Ask about your documents").press("Enter");
  }
  await source.first().click();
  await expect(page.getByLabel("PDF page number")).toHaveValue("3");
  await expect(
    page.getByRole("img", { name: /Original PDF page 3/ }),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await fs.mkdir(".local/browser-evidence", { recursive: true });
  await page.screenshot({
    path: ".local/browser-evidence/mobile-source.png",
    fullPage: true,
  });
  await page.getByRole("button", { name: "Back to chat" }).click();
  await expect(page.getByLabel("Ask about your documents")).toBeVisible();
  await expect(page.getByLabel("Ask about your documents")).toBeFocused();
});
test("tablet restores a conversation and its scoped citation without horizontal workspace scrolling", async ({ page, context }) => {
  await authenticate(context);
  await page.setViewportSize({ width: 1024, height: 768 });
  await page.goto("/?conversation=22222222-2222-4222-8222-222222222222");
  await expect(page.getByRole("heading", { name: "Browser fixture conversation" })).toBeVisible();
  await expect(page.getByLabel("Ask about your documents")).toBeEnabled();
  const source = page.getByRole("button", { name: /Open Browser fixture.*page 3/ });
  if (!(await source.count())) {
    await page.getByLabel("Ask about your documents").fill("Show a tablet fixture source");
    await page.getByLabel("Ask about your documents").press("Enter");
  }
  await expect(source.first()).toBeVisible();
  await source.first().click();
  await expect(page.getByRole("img", { name: /Original PDF page 3/ })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.getByRole("button", { name: "Back to chat" }).click();
  await expect(page.getByLabel("Ask about your documents")).toBeFocused();
});
test("authentication screens remain keyboard accessible on desktop and mobile", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Welcome back" }),
  ).toBeVisible();
  await page.getByLabel("Email address").focus();
  await page.keyboard.press("Tab");
  await expect(
    page.getByRole("button", { name: "Forgot password?" }),
  ).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByLabel("Password")).toBeFocused();
  await fs.mkdir(".local/browser-evidence", { recursive: true });
  await page.screenshot({
    path: ".local/browser-evidence/auth-desktop.png",
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "Create an account" }).click();
  await expect(
    page.getByRole("heading", { name: "Create your workspace" }),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: ".local/browser-evidence/auth-mobile.png",
    fullPage: true,
  });
});
