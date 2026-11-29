// Isolated browser fixtures. This is not an AI/API implementation or a retrieval evaluation.
import http from "node:http";
const time = "2026-10-28T10:00:00Z";
const doc = {
  id: "11111111-1111-4111-8111-111111111111",
  title: "Browser fixture — three original pages",
  filename: "browser-fixture.pdf",
  status: "ready",
  page_count: 3,
  created_at: time,
  updated_at: time,
  error_code: null,
};
const chat = {
  id: "22222222-2222-4222-8222-222222222222",
  title: "Browser fixture conversation",
  document_ids: [doc.id],
  scope_available: true,
  created_at: time,
  updated_at: time,
};
const citation = {
  id: "33333333-3333-4333-8333-333333333333",
  document_id: doc.id,
  page_id: "44444444-4444-4444-8444-444444444443",
  page_number: 3,
  rank: 1,
  index_version: "55555555-5555-4555-8555-555555555555",
};
const user = {
  id: "66666666-6666-4666-8666-666666666666",
  aud: "authenticated",
  role: "authenticated",
  email: "browser-fixture@example.invalid",
  app_metadata: { provider: "email", providers: ["email"] },
  user_metadata: {},
  created_at: time,
};
const messages = [];
function pdfFixture() {
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R 5 0 R 7 0 R] /Count 3 >>",
  ];
  for (let page = 1; page <= 3; page++) {
    const links = page === 3 ? " 0 -40 Td (Go to fixture page two) Tj 0 -30 Td (Safe external fixture link) Tj 0 -30 Td (Unsafe link stays inert) Tj" : "";
    const content = `BT /F1 20 Tf 40 720 Td (BROWSER FIXTURE - PAGE ${page}) Tj 0 -40 Td /F1 12 Tf (Test PDF navigation only. Not real retrieval evidence.) Tj${links} ET`;
    objects.push(
      `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /Font << /F1 9 0 R >> >> /Contents ${page * 2 + 2} 0 R ${page === 3 ? "/Annots [10 0 R 11 0 R 12 0 R]" : ""} >>`,
    );
    objects.push(
      `<< /Length ${content.length} >>\nstream\n${content}\nendstream`,
    );
  }
  objects.push("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>");
  objects.push("<< /Type /Annot /Subtype /Link /Rect [40 630 250 650] /Border [0 0 0] /Dest [5 0 R /Fit] >>");
  objects.push("<< /Type /Annot /Subtype /Link /Rect [40 600 250 620] /Border [0 0 0] /A << /S /URI /URI (https://example.invalid/pixelrag-fixture) >> >>");
  objects.push("<< /Type /Annot /Subtype /Link /Rect [40 570 250 590] /Border [0 0 0] /A << /S /URI /URI (javascript:alert\\(1\\)) >> >>");
  let output = "%PDF-1.7\n";
  const offsets = [0];
  objects.forEach((obj, index) => {
    offsets.push(Buffer.byteLength(output));
    output += `${index + 1} 0 obj\n${obj}\nendobj\n`;
  });
  const xref = Buffer.byteLength(output);
  output += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  offsets.slice(1).forEach((offset) => {
    output += `${offset.toString().padStart(10, "0")} 00000 n \n`;
  });
  return Buffer.from(
    `${output}trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`,
  );
}
const server = http.createServer(async (request, response) => {
  response.setHeader("Access-Control-Allow-Origin", "http://127.0.0.1:3101");
  response.setHeader(
    "Access-Control-Allow-Headers",
    "authorization, content-type, apikey, x-client-info, idempotency-key, x-supabase-api-version",
  );
  response.setHeader(
    "Access-Control-Allow-Methods",
    "GET, POST, PATCH, DELETE, OPTIONS",
  );
  response.setHeader("Cache-Control", "no-store");
  if (request.method === "OPTIONS") {
    response.writeHead(204).end();
    return;
  }
  const path = new URL(request.url, "http://127.0.0.1:3199").pathname;
  const send = (payload, status = 200) => {
    response
      .writeHead(status, { "Content-Type": "application/json" })
      .end(JSON.stringify(payload));
  };
  if (path === "/healthz") return send({ status: "ok" });
  if (path === "/auth/v1/user") return send(user);
  if (path === "/auth/v1/logout") {
    response.writeHead(204).end();
    return;
  }
  if (path === "/fixture.pdf") {
    response
      .writeHead(200, { "Content-Type": "application/pdf" })
      .end(pdfFixture());
    return;
  }
  if (!request.headers.authorization?.startsWith("Bearer "))
    return send(
      {
        error: {
          code: "unauthenticated",
          message: "Fixture token required",
          request_id: citation.id,
        },
      },
      401,
    );
  if (path === "/v1/documents")
    return send({ items: [doc], next_cursor: null });
  if (path === "/v1/conversations")
    return send(
      request.method === "POST" ? chat : { items: [chat], next_cursor: null },
      request.method === "POST" ? 201 : 200,
    );
  if (path === `/v1/documents/${doc.id}/pages`)
    return send({
      items: [1, 2, 3].map((number) => ({
        id: `44444444-4444-4444-8444-44444444444${number}`,
        document_id: doc.id,
        page_number: number,
        width: 600,
        height: 800,
      })),
    });
  if (path === `/v1/documents/${doc.id}/content`)
    return send({
      url: "http://127.0.0.1:3199/fixture.pdf",
      expires_at: new Date(Date.now() + 300_000).toISOString(),
      content_type: "application/pdf",
    });
  if (path === `/v1/conversations/${chat.id}/messages`) {
    if (request.method === "POST") {
      let body = "";
      for await (const part of request) body += part;
      const input = JSON.parse(body);
      const key = request.headers["idempotency-key"];
      const existing = messages.find((item) => item.id === key);
      if (existing)
        return send(
          {
            user_message: existing,
            assistant_message: messages[messages.indexOf(existing) + 1],
          },
          201,
        );
      const userMessage = {
        id: key,
        conversation_id: chat.id,
        role: "user",
        status: "completed",
        content: input.content,
        answer_status: null,
        citations: [],
        created_at: time,
        error_code: null,
      };
      const answer = {
        ...userMessage,
        id: crypto.randomUUID(),
        role: "assistant",
        content:
          "This is an isolated browser fixture answer. Its citation targets original PDF page three.",
        answer_status: "grounded",
        citations: [citation],
        created_at: "2026-10-28T10:00:01Z",
      };
      messages.push(userMessage, answer);
      return send(
        { user_message: userMessage, assistant_message: answer },
        201,
      );
    }
    return send({ items: messages, next_cursor: null });
  }
  return send(
    {
      error: {
        code: "not_found",
        message: "Fixture route unavailable",
        request_id: citation.id,
      },
    },
    404,
  );
});
server.listen(3199, "127.0.0.1");
