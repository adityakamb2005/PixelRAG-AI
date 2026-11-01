const conversationIdPattern = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

// Persist only the selected resource identifier in the address bar. The API must
// authorize every restoration; no messages, source URLs or sessions are cached.
export function rememberConversation(id: string | null): void {
  if (id !== null && !conversationIdPattern.test(id)) return;
  const url = new URL(window.location.href);
  if (id) url.searchParams.set("conversation", id);
  else url.searchParams.delete("conversation");
  window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
}

export function rememberedConversation(): string | null {
  const id = new URL(window.location.href).searchParams.get("conversation");
  if (id && conversationIdPattern.test(id)) return id;
  if (id !== null) rememberConversation(null);
  return null;
}
