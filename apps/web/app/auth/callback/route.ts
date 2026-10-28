import { NextResponse } from "next/server";
import { serverAuth } from "@/lib/supabase/server";
import { publicConfig } from "@/lib/config";
export async function GET(request: Request) {
  const { config } = publicConfig();
  if (!config)
    return NextResponse.json(
      { error: "Authentication is not configured" },
      { status: 503 },
    );
  const url = new URL(request.url);
  const code = url.searchParams.get("code");
  const recovery = url.searchParams.get("next") === "/?recovery=1";
  if (code) {
    const client = await serverAuth();
    const { error } = await client.auth.exchangeCodeForSession(code);
    if (!error)
      return NextResponse.redirect(
        new URL(recovery ? "/?recovery=1" : "/", config.appUrl),
      );
  }
  return NextResponse.redirect(new URL("/?auth_error=1", config.appUrl));
}
