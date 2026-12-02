/**
 * Backend-for-frontend proxy.
 *
 * The browser only talks to this Next.js server; the API key is attached here,
 * server-side, so it is never shipped to the client bundle. Request/response
 * bodies are streamed (uploads of large PDFs are not buffered in memory).
 */
import { NextRequest } from "next/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";
const API_KEY = process.env.API_KEY ?? "";
const FORWARD_RESPONSE_HEADERS = ["content-type", "content-disposition", "x-request-id", "retry-after"];

async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  if (path.some((seg) => seg === ".." || seg === ".")) {
    return Response.json({ error: { code: "BAD_REQUEST", message: "invalid path" } }, { status: 400 });
  }
  const target = new URL(`/api/v1/${path.map(encodeURIComponent).join("/")}`, BACKEND_URL);
  target.search = req.nextUrl.search;

  const headers = new Headers({ "x-api-key": API_KEY, "x-request-id": crypto.randomUUID() });
  const contentType = req.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);

  const init: RequestInit & { duplex?: "half" } = { method: req.method, headers, cache: "no-store" };
  if (req.method !== "GET" && req.method !== "HEAD") {
    init.body = req.body;
    init.duplex = "half";
  }
  let upstream: Response;
  try {
    upstream = await fetch(target, init);
  } catch {
    return Response.json({ error: { code: "UNAVAILABLE", message: "Backend is not reachable" } }, { status: 503 });
  }
  const out = new Headers();
  for (const h of FORWARD_RESPONSE_HEADERS) {
    const v = upstream.headers.get(h);
    if (v) out.set(h, v);
  }
  return new Response(upstream.body, { status: upstream.status, headers: out });
}

export { proxy as GET, proxy as POST, proxy as PATCH, proxy as DELETE };
