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

function contrastRatio(foreground, background) {
  const luminance = (color) => {
    const channels = color.match(/^rgb\((\d+), (\d+), (\d+)\)$/)?.slice(1);
    expect(channels, `Opaque RGB color expected for ${color}`).toHaveLength(3);
    const [red, green, blue] = channels.map((channel) => {
      const intensity = Number(channel) / 255;
      return intensity <= 0.04045
        ? intensity / 12.92
        : ((intensity + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
  };
  const first = luminance(foreground);
  const second = luminance(background);
  return (Math.max(first, second) + 0.05) / (Math.min(first, second) + 0.05);
}
for (const width of [390, 1440]) {
  test(`workspace skip links reach both panel landmarks at ${width}px`, async ({ page, context }) => {
    await authenticate(context);
    await page.setViewportSize({ width, height: 860 });
    await page.goto("/");
    const conversation = page.getByRole("region", { name: "AI conversation" });
    const viewer = page.getByRole("region", { name: "Source viewer" });
    const chatLink = page.getByRole("link", { name: "Skip to conversation" });
    const sourcesLink = page.getByRole("link", { name: "Skip to sources" });
    await expect(conversation).toBeVisible();
    await page.keyboard.press("Tab");
    await expect(chatLink).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(sourcesLink).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(viewer).toBeFocused();
    await chatLink.focus();
    await page.keyboard.press("Enter");
    await expect(conversation).toBeFocused();
    await expect(page).toHaveURL(/\/$/);
  });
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
  const library = page.getByRole("button", { name: "Library", exact: true });
  const touchTargets = [library, page.getByRole("button", { name: "Chat", exact: true })];
  await library.click();
  await expect(page.getByRole("dialog", { name: "Document library" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(library).toBeFocused();
  await library.click();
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
  for (const label of ["Previous page", "Next page", "Zoom in", "Zoom out", "Fit page width", "Refresh source"]) {
    touchTargets.push(page.getByRole("button", { name: label, exact: true }));
  }
  for (const target of [...touchTargets, page.getByLabel("PDF page number")]) {
    const bounds = await target.boundingBox();
    expect(bounds?.width).toBeGreaterThanOrEqual(44);
    expect(bounds?.height).toBeGreaterThanOrEqual(44);
  }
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
  const send = await page.getByRole("button", { name: "Send question" }).boundingBox();
  expect(send?.width).toBeGreaterThanOrEqual(44);
  expect(send?.height).toBeGreaterThanOrEqual(44);
  await source.first().press("Enter");
  const viewer = page.getByRole("region", { name: "Source viewer" });
  await expect(viewer.getByRole("heading", { level: 2 })).toBeFocused();
  await expect(viewer.getByRole("img", { name: /Original PDF page 3/ })).toBeVisible();
});

test("citation remains usable at the CSS viewport of a 1440px window at 200% zoom", async ({ page, context }) => {
  await authenticate(context);
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("/?conversation=22222222-2222-4222-8222-222222222222");
  await expect(page.getByRole("complementary", { name: "Document library" })).toBeVisible();
  await page.setViewportSize({ width: 720, height: 480 });
  await expect(page.getByRole("complementary", { name: "Document library" })).toBeHidden();
  const question = page.getByLabel("Ask about your documents");
  await expect(question).toBeEnabled();
  await question.fill("Show the original page with the zoomed workspace");
  await question.press("Enter");
  await page.getByRole("button", { name: /Open Browser fixture.*page 3/ }).last().click();
  await expect(page.getByRole("img", { name: /Original PDF page 3/ })).toBeVisible();
  const numberInput = page.getByLabel("PDF page number");
  await expect(numberInput).toHaveValue("3");
  for (const theme of ["light", "dark"]) {
    const styles = await numberInput.evaluate((input) => {
      const { color, backgroundColor, borderTopColor } = getComputedStyle(input);
      return { color, backgroundColor, borderTopColor };
    });
    expect(contrastRatio(styles.color, styles.backgroundColor), `${theme} input text`).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(styles.borderTopColor, styles.backgroundColor), `${theme} input boundary`).toBeGreaterThanOrEqual(3);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    if (theme === "light") {
      await page.getByRole("button", { name: "Use dark theme" }).click();
      await expect(page.getByRole("button", { name: "Use light theme" })).toBeVisible();
    }
  }
  await page.getByRole("button", { name: "Back to chat" }).click();
  await expect(question).toBeFocused();
});

test("desktop resizing has 44px pointer targets, keyboard bounds and persisted widths", async ({ page, context }) => {
  await authenticate(context);
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Upload PDF", exact: true })).toBeVisible();
  const library = page.getByRole("separator", { name: "Resize document library" });
  const sources = page.getByRole("separator", { name: "Resize source viewer" });
  const expected = [];
  for (const [separator, delta, edge] of [[library, 24, "left"], [sources, -16, "right"]]) {
    const target = await separator.locator("[data-resize-hit]").boundingBox();
    const gutter = await separator.boundingBox();
    expect(target.width).toBeGreaterThanOrEqual(44);
    expect(target.height).toBeGreaterThanOrEqual(44);
    expect(gutter.width).toBe(8);
    // The expanded target occupies blank header padding, not another control.
    for (const button of await page.getByRole("button").all()) {
      const box = await button.boundingBox();
      if (!box) continue;
      const overlap = Math.min(target.x + target.width, box.x + box.width) > Math.max(target.x, box.x) &&
        Math.min(target.y + target.height, box.y + box.height) > Math.max(target.y, box.y);
      expect(overlap).toBe(false);
    }
    const before = Number(await separator.getAttribute("aria-valuenow"));
    const x = edge === "left" ? target.x + 2 : target.x + target.width - 2;
    expect(edge === "left" ? x < gutter.x : x > gutter.x + gutter.width).toBe(true);
    await page.mouse.move(x, target.y + target.height / 2);
    await page.mouse.down();
    await page.mouse.move(x + delta, target.y + target.height / 2);
    await page.mouse.up();
    const value = before + (edge === "left" ? delta : -delta);
    await expect(separator).toHaveAttribute("aria-valuenow", String(value));
    expected.push(value);
  }
  await page.reload();
  await expect(library).toHaveAttribute("aria-valuenow", String(expected[0]));
  await expect(sources).toHaveAttribute("aria-valuenow", String(expected[1]));
  await library.focus();
  await page.keyboard.press("Home");
  await expect(library).toHaveAttribute("aria-valuenow", "200");
  await page.keyboard.press("End");
  await expect(library).toHaveAttribute("aria-valuenow", "320");
  await sources.focus();
  await page.keyboard.press("Home");
  await expect(sources).toHaveAttribute("aria-valuenow", "400");
  expect(await page.getByRole("region", { name: "AI conversation" }).evaluate((element) => element.getBoundingClientRect().width)).toBeGreaterThanOrEqual(360);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test("PDF text and safe link layers follow original pages without executing active links", async ({ page, context }) => {
  await authenticate(context);
  await page.setViewportSize({ width: 1440, height: 960 });
  const errors = [];
  let externalRequests = 0;
  page.on("pageerror", (error) => errors.push(error.message));
  await page.route("https://example.invalid/**", (route) => { externalRequests++; return route.abort(); });
  await page.goto("/?conversation=22222222-2222-4222-8222-222222222222");
  const citation = page.getByRole("button", { name: /Open Browser fixture.*page 3/ });
  if (!(await citation.count())) {
    await page.getByLabel("Ask about your documents").fill("Show a PDF accessibility fixture");
    await page.getByLabel("Ask about your documents").press("Enter");
  }
  await citation.first().click();
  const text = page.getByRole("document", { name: "Selectable original PDF text, page 3" });
  await expect(text).toContainText("BROWSER FIXTURE - PAGE 3");
  const links = page.getByRole("group", { name: "PDF link annotations, page 3" });
  await expect(links.getByRole("link")).toHaveCount(2);
  const external = links.getByRole("link", { name: "https://example.invalid/pixelrag-fixture" });
  await expect(external).toHaveAttribute("target", "_blank");
  await expect(external).toHaveAttribute("rel", "noopener noreferrer");
  await expect(external).toHaveAttribute("referrerpolicy", "no-referrer");
  await expect(page.locator('a[href^="javascript:"]')).toHaveCount(0);
  expect(externalRequests).toBe(0);
  await links.getByRole("link", { name: /Go to linked PDF page|Go to fixture page two/ }).click();
  await expect(page.getByLabel("PDF page number")).toHaveValue("2");
  await expect(page.getByRole("document", { name: "Selectable original PDF text, page 2" })).toContainText("BROWSER FIXTURE - PAGE 2");
  await expect(page.getByRole("img", { name: /Original PDF page 2/ })).toBeVisible();
  await expect(page.getByRole("document", { name: "Selectable original PDF text, page 3" })).toHaveCount(0);
  await citation.first().click();
  await expect(page.getByLabel("PDF page number")).toHaveValue("3");
  await expect(page.getByRole("document", { name: "Selectable original PDF text, page 3" })).toContainText("BROWSER FIXTURE - PAGE 3");
  expect(errors).toEqual([]);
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
