import { NextRequest } from "next/server";
import { beforeEach, expect, it, vi } from "vitest";
import type { CookieOptions } from "@supabase/ssr";

const mocks = vi.hoisted(() => ({
  createServerClient: vi.fn(),
  getUser: vi.fn(),
  config: {
    supabaseUrl: "https://project.supabase.co",
    supabaseKey: "public-fixture-key",
    appUrl: "https://app.example.com",
    apiUrl: "https://api.example.com",
  },
}));
vi.mock("@supabase/ssr", () => ({ createServerClient: mocks.createServerClient }));
vi.mock("@/lib/config", () => ({ publicConfig: () => ({ config: mocks.config, missing: [] }) }));
import { proxy } from "@/proxy";

type SessionOptions = {
  cookieOptions: CookieOptions;
  cookies: {
    getAll: () => { name: string; value: string }[];
    setAll: (values: { name: string; value: string; options: CookieOptions }[]) => void;
  };
};

beforeEach(() => {
  vi.clearAllMocks();
  mocks.config.appUrl = "https://app.example.com";
  mocks.getUser.mockResolvedValue({ data: { user: null }, error: null });
  mocks.createServerClient.mockReturnValue({ auth: { getUser: mocks.getUser } });
});

it("validates the session with Supabase and prevents shared caching even without a user", async () => {
  const result = await proxy(new NextRequest("https://app.example.com/"));
  expect(mocks.getUser).toHaveBeenCalledExactlyOnceWith();
  expect(result.headers.get("Cache-Control")).toBe("private, no-store");
  expect(mocks.createServerClient).toHaveBeenCalledWith(
    mocks.config.supabaseUrl, mocks.config.supabaseKey, expect.any(Object),
  );
});

it.each([
  ["https://app.example.com", true],
  ["http://localhost:3000", false],
])("preserves refresh cookies and SameSite/Secure policy for %s", async (appUrl, secure) => {
  mocks.config.appUrl = appUrl;
  const request = new NextRequest(appUrl, { headers: { Cookie: "sb-fixture-session=old-fixture" } });
  mocks.getUser.mockImplementation(async () => {
    const options = mocks.createServerClient.mock.calls[0][2] as SessionOptions;
    expect(options.cookieOptions).toEqual({ path: "/", sameSite: "lax", secure });
    expect(options.cookies.getAll()).toContainEqual({ name: "sb-fixture-session", value: "old-fixture" });
    options.cookies.setAll([{ name: "sb-fixture-session", value: "new-fixture", options: {
      path: "/", sameSite: "lax", secure, httpOnly: true,
    } }]);
    return { data: { user: { id: "fixture" } }, error: null };
  });
  const result = await proxy(request);
  expect(request.cookies.get("sb-fixture-session")?.value).toBe("new-fixture");
  expect(result.cookies.get("sb-fixture-session")).toMatchObject({
    value: "new-fixture", path: "/", sameSite: "lax", secure, httpOnly: true,
  });
  expect(result.headers.get("Cache-Control")).toBe("private, no-store");
});
