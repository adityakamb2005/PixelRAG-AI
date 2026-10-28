import { createBrowserClient } from "@supabase/ssr";
import type { PublicConfig } from "@/lib/config";
export function browserAuth(config: PublicConfig) {
  return createBrowserClient(config.supabaseUrl, config.supabaseKey, {
    cookieOptions: {
      path: "/",
      sameSite: "lax",
      secure: new URL(config.appUrl).protocol === "https:",
    },
  });
}
