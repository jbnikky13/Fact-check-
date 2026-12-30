export interface Env {
  SEEN: KVNamespace;
  PENDING: KVNamespace;
  TELEGRAM_BOT_TOKEN: string;
  TELEGRAM_CHAT_ID: string;
  ANTHROPIC_API_KEY: string;
  BRAVE_API_KEY: string;
  GITHUB_TOKEN: string;
  GITHUB_REPO: string; // "username/repo"
}

const QUERIES = [
  "nanotech in food claim",
  "viral health claim fake",
  "fake medicine recall warning",
];

const OFFICIAL_SITES = "site:who.int OR site:fda.gov OR site:nafdac.gov.ng OR site:efsa.europa.eu";

export default {
  async scheduled(_event: ScheduledController, env: Env, ctx: ExecutionContext) {
    ctx.waitUntil(runSearch(env));
  },

  async fetch(req: Request, env: Env): Promise<Response> {
    if (req.method !== "POST") return new Response("ok");
    const update: any = await req.json();
    if (update.callback_query) await handleCallback(update.callback_query, env);
    return new Response("ok");
  },
};

async function runSearch(env: Env) {
  for (const q of QUERIES) {
    const items = await braveSearch(q, env, "news");
    for (const item of items) {
      const key = await sha(item.url);
      if (await env.SEEN.get(key)) continue;
      await env.SEEN.put(key, "1", { expirationTtl: 60 * 60 * 24 * 90 });

      const analysis = await analyze(item, env);
      if (!analysis) continue;

      const id = key.slice(0, 10);
      await env.PENDING.put(
        id,
        JSON.stringify({ ...analysis, url: item.url, title: item.title }),
        { expirationTtl: 60 * 60 * 24 * 14 }
      );
      await notify(env, analysis, item.url, id);
    }
  }
}

async function analyze(item: any, env: Env) {
  const official = await braveSearch(`${item.title} ${OFFICIAL_SITES}`, env, "web");

  const prompt = `You are a health fact-checker. Using ONLY the text below, decide whether this is a health claim and assess it.
Return JSON only, no other text:
{"is_health_claim": boolean, "claim": string, "verdict": "false" | "misleading" | "unverified" | "true", "summary": string, "evidence": [{"source": string, "url": string}]}
Rules:
- Use "false" or "misleading" only if an official source below supports that conclusion.
- If no official source supports a verdict, use "unverified".
- Only use URLs that appear in the official search results. Never invent URLs.

ARTICLE:
Title: ${item.title}
Description: ${item.description ?? ""}
URL: ${item.url}

OFFICIAL SEARCH RESULTS:
${official.map((r: any) => `${r.title} | ${r.url} | ${r.description ?? ""}`).join("\n") || "(none found)"}`;

  const res = await fetch("https://api.anthropic.com/v1/messages", {
    method: "POST",
    headers: {
      "x-api-key": env.ANTHROPIC_API_KEY,
      "anthropic-version": "2023-06-01",
      "content-type": "application/json",
    },
    body: JSON.stringify({
      model: "claude-haiku-5-5",
      max_tokens: 800,
      messages: [{ role: "user", content: prompt }],
    }),
  });
  const data: any = await res.json();
  const text: string = data.content?.[0]?.text ?? "";
  const match = text.match(/\{[\s\S]*\}/);
  if (!match) return null;
  try {
    const parsed = JSON.parse(match[0]);
    return parsed.is_health_claim ? parsed : null;
  } catch {
    return null;
  }
}

async function braveSearch(q: string, env: Env, kind: "news" | "web") {
  const r = await fetch(
    `https://api.search.brave.com/res/v1/${kind}/search?q=${encodeURIComponent(q)}&count=5`,
    { headers: { "X-Subscription-Token": env.BRAVE_API_KEY, Accept: "application/json" } }
  );
  const d: any = await r.json();
  return d.results ?? d.web?.results ?? [];
}

async function notify(env: Env, a: any, url: string, id: string) {
  const firstEvidence = a.evidence?.[0]?.url ?? "no official source found";
  const text = `[${a.verdict.toUpperCase()}] ${a.claim}\n\n${a.summary}\n\nOriginal: ${url}\nEvidence: ${firstEvidence}\n\nVerify every link before publishing.`;
  await tg(env, "sendMessage", {
    chat_id: env.TELEGRAM_CHAT_ID,
    text,
    reply_markup: {
      inline_keyboard: [[
        { text: "Publish", callback_data: `approve:${id}` },
        { text: "Reject", callback_data: `reject:${id}` },
      ]],
    },
  });
}

async function handleCallback(cb: any, env: Env) {
  if (String(cb.message?.chat?.id) !== String(env.TELEGRAM_CHAT_ID)) return;

  const [action, id] = cb.data.split(":");
  const raw = await env.PENDING.get(id);
  if (!raw) {
    return tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Expired" });
  }
  await env.PENDING.delete(id);

  if (action === "approve") {
    const item = JSON.parse(raw);
    const date = new Date().toISOString().slice(0, 10);
    await writeFile(env, `reports/${date}-${id}.md`, toMarkdown(item), `Add fact-check ${id}`);
    await tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Published" });
  } else {
    await tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Rejected" });
  }
}

function toMarkdown(item: any) {
  const ev =
    (item.evidence ?? []).map((e: any) => `- ${e.source}: ${e.url}`).join("\n") ||
    "- No official source found";
  return `# ${item.claim}

**Verdict:** ${item.verdict}

${item.summary}

## Evidence
${ev}

## Original post
${item.url}

_Reviewed by: [name], [date]_
`;
}

async function writeFile(env: Env, path: string, content: string, message: string) {
  const b64 = btoa(unescape(encodeURIComponent(content)));
  const r = await fetch(`https://api.github.com/repos/${env.GITHUB_REPO}/contents/${path}`, {
    method: "PUT",
    headers: {
      Authorization: `Bearer ${env.GITHUB_TOKEN}`,
      "User-Agent": "factcheck-bot",
      Accept: "application/vnd.github+json",
      "content-type": "application/json",
    },
    body: JSON.stringify({ message, content: b64 }),
  });
  if (!r.ok) throw new Error(`GitHub write failed: ${await r.text()}`);
}

function tg(env: Env, method: string, body: unknown) {
  return fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

async function sha(s: string) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, "0")).join("");
}
