import postgres from "npm:postgres@3.4.4";

const FEED_URL = Deno.env.get("FEED_URL") ?? "https://stcp-proxy.onrender.com/";
const COLLECT_KEY = Deno.env.get("COLLECT_KEY") ?? "";
const sql = postgres(Deno.env.get("SUPABASE_DB_URL")!, { max: 1, prepare: false, idle_timeout: 20 });

Deno.serve(async (req) => {
  if (!COLLECT_KEY || req.headers.get("x-collect-key") !== COLLECT_KEY) {
    return new Response("unauthorized", { status: 401 });
  }

  let feed: unknown = null;
  let err: string | null = null;
  try {
    const r = await fetch(FEED_URL, { signal: AbortSignal.timeout(100_000) });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    feed = await r.json();
    if (!Array.isArray(feed)) throw new Error("feed is not a JSON array");
  } catch (e) {
    feed = null;
    err = `${(e as Error).name}: ${(e as Error).message}`.slice(0, 300);
  }

  try {
    const payload = feed === null ? null : sql.json(feed as postgres.JSONValue);
    const [row] = await sql`select public.collect_poll(${payload}::jsonb, ${err}::text) as r`;
    return Response.json(row.r, { status: err ? 502 : 200 });
  } catch (e) {
    return Response.json({ ok: false, error: `db: ${(e as Error).message}` }, { status: 500 });
  }
});
