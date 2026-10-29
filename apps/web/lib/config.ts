export type PublicConfig = {
  supabaseUrl: string;
  supabaseKey: string;
  apiUrl: string;
  appUrl: string;
};
type Env = Record<string, string | undefined>;
function isPublicSupabaseKey(key: string): boolean {
  if (/^sb_publishable_[A-Za-z0-9_-]+$/.test(key)) return true;
  // Inspect legacy key type only; JWT authentication is verified by the API.
  try {
    const parts = key.split(".");
    if (parts.length !== 3) return false;
    const payload = JSON.parse(
      atob(parts[1].replace(/-/g, "+").replace(/_/g, "/")),
    );
    return payload.role === "anon";
  } catch {
    return false;
  }
}
export function readConfig(env: Env): {
  config: PublicConfig | null;
  missing: string[];
} {
  const names = [
    "NEXT_PUBLIC_SUPABASE_URL",
    "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY",
    "NEXT_PUBLIC_API_BASE_URL",
    "NEXT_PUBLIC_APP_URL",
  ];
  const missing = names.filter(
    (name) => !env[name] || /REPLACE_|YOUR_PROJECT/.test(env[name]!),
  );
  for (const name of names.filter((name) => name.endsWith("URL"))) {
    if (missing.includes(name)) continue;
    try {
      const url = new URL(env[name]!);
      if (
        url.username ||
        url.password ||
        url.search ||
        url.hash ||
        !["https:", "http:"].includes(url.protocol) ||
        (url.protocol !== "https:" &&
          !["localhost", "127.0.0.1", "[::1]"].includes(url.hostname))
      )
        missing.push(name);
    } catch {
      missing.push(name);
    }
  }
  const keyName = "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY";
  if (!missing.includes(keyName) && !isPublicSupabaseKey(env[keyName]!))
    missing.push(keyName);
  if (missing.length) return { config: null, missing };
  return {
    config: {
      supabaseUrl: env[names[0]]!,
      supabaseKey: env[names[1]]!,
      apiUrl: env[names[2]]!.replace(/\/$/, ""),
      appUrl: env[names[3]]!.replace(/\/$/, ""),
    },
    missing: [],
  };
}
export function publicConfig() {
  return readConfig({
    NEXT_PUBLIC_SUPABASE_URL: process.env.NEXT_PUBLIC_SUPABASE_URL,
    NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY:
      process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY,
    NEXT_PUBLIC_API_BASE_URL: process.env.NEXT_PUBLIC_API_BASE_URL,
    NEXT_PUBLIC_APP_URL: process.env.NEXT_PUBLIC_APP_URL,
  });
}
