import { createServerClient } from "@supabase/ssr";
import { cookies } from "next/headers";
import { publicConfig } from "@/lib/config";
export async function serverAuth() {
  const { config } = publicConfig();
  if (!config) throw new Error("Authentication is not configured");
  const store = await cookies();
  return createServerClient(config.supabaseUrl, config.supabaseKey, {
    cookieOptions: {
      path: "/",
      sameSite: "lax",
      secure: new URL(config.appUrl).protocol === "https:",
    },
    cookies: {
      getAll: () => store.getAll(),
      setAll: (values) => {
        values.forEach(({ name, value, options }) =>
          store.set(name, value, options),
        );
      },
    },
  });
}
