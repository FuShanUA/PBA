#!/usr/bin/env node
// Incremental X search for Palantir contract posts from @PLTRs_Palantir.
//
// Usage: node tools/fetch_x_contracts.mjs --since=2026-12-20 [--out=data/contracts_x_new.json]
// Cookies are read from X_COOKIES (default: the research folder's cookies.json).
// Writes the same tweet shape as the original crawl so the Python merger can
// treat old and new tweets identically.

import { ClientTransaction, fetchXDocument } from "x-client-transaction-id";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));

function parseArgs(argv) {
  const args = {};
  for (const raw of argv) {
    const match = raw.match(/^--([^=]+)(?:=(.*))?$/);
    if (match) args[match[1]] = match[2] === undefined ? "true" : match[2];
  }
  return args;
}

const args = parseArgs(process.argv.slice(2));
const since = args.since;
const out = path.resolve(ROOT, args.out || "data/contracts_x_new.json");
const cookiesPath = process.env.X_COOKIES
  || "/Users/shanfu/Documents/ChatGPT/Tech Fix/palantir_contracts/cookies.json";

if (!since) {
  console.error("usage: fetch_x_contracts.mjs --since=YYYY-MM-DD [--out=file]");
  process.exit(2);
}

const QUERIES = [
  "from:PLTRs_Palantir (contract OR agreement OR award OR signed OR wins OR received)",
  "from:PLTRs_Palantir (extends OR expanded OR IDIQ OR BPA OR deal OR pilot)",
  'from:PLTRs_Palantir "task order"',
  'from:PLTRs_Palantir "sole source"',
];

const BEARER = "AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA";
const QUERY_ID = "sWZ1gDRWJeyq091NSuyu8A";
const FEATURES = Object.fromEntries(
  JSON.parse(fs.readFileSync(path.join(ROOT, "tools", "x_search_features.json"), "utf8"))
    .map((name) => [name, true])
);

let cookies;
try {
  cookies = JSON.parse(fs.readFileSync(cookiesPath, "utf8"));
} catch (error) {
  console.error(`cannot read X cookies from ${cookiesPath}: ${error.message}`);
  process.exit(3);
}
if (!cookies.auth_token || !cookies.ct0) {
  console.error("X cookies are missing auth_token/ct0; re-login and update cookies.json");
  process.exit(3);
}

function extractTweets(payload) {
  const tweets = [];
  const instructions =
    payload?.data?.search_by_raw_query?.search_timeline?.timeline?.instructions || [];
  for (const instruction of instructions) {
    const entries = instruction.entries || (instruction.entry ? [instruction.entry] : []);
    for (const entry of entries) {
      const content = entry.content || {};
      const item = content.itemContent || {};
      if (item.__typename !== "TimelineTweet") continue;
      let result = item.tweet_results?.result || {};
      if (result.__typename === "TweetWithVisibilityResults") result = result.tweet || {};
      const legacy = result.legacy || {};
      const user = result.core?.user_results?.result || {};
      const userLegacy = user.legacy || {};
      const media = legacy.extended_entities?.media || legacy.entities?.media || [];
      const retweeted = legacy.retweeted_status_result?.result || null;
      const retweetedLegacy = retweeted?.legacy || {};
      const quoted = legacy.quoted_status_result?.result || null;
      tweets.push({
        id: result.rest_id || legacy.id_str,
        created_at: legacy.created_at,
        text: legacy.full_text,
        user: userLegacy.screen_name || null,
        name: userLegacy.name || null,
        is_retweet: Boolean(legacy.retweeted_status_result),
        retweeted: retweeted
          ? {
              id: retweeted.rest_id || retweetedLegacy.id_str,
              text: retweetedLegacy.full_text,
              created_at: retweetedLegacy.created_at,
            }
          : null,
        is_quote: Boolean(quoted),
        quoted: quoted
          ? { id: quoted.rest_id || quoted.legacy?.id_str || null }
          : null,
        in_reply_to: legacy.in_reply_to_status_id_str || null,
        conversation_id: legacy.conversation_id_str || null,
        metrics: {
          retweet: legacy.retweet_count || 0,
          favorite: legacy.favorite_count || 0,
          reply: legacy.reply_count || 0,
          quote: legacy.quote_count || 0,
          bookmark: legacy.bookmark_count || 0,
          view: String(result.views?.count ?? ""),
        },
        media: media.map((entry) => ({
          type: entry.type,
          url: entry.media_url_https,
          expanded_url: entry.expanded_url,
        })),
        lang: legacy.lang || "",
        urls: (legacy.entities?.urls || []).map((entry) => entry.expanded_url),
      });
    }
  }
  return tweets;
}

async function fetchPage(transaction, query) {
  const variables = {
    rawQuery: `${query} since:${since}`,
    count: 100,
    querySource: "typed_query",
    product: "Latest",
  };
  const params = new URLSearchParams({
    variables: JSON.stringify(variables),
    features: JSON.stringify(FEATURES),
  });
  const route = `/graphql/${QUERY_ID}/SearchTimeline`;
  const transactionId = await transaction.generateTransactionId("GET", route);
  const response = await fetch(`https://x.com/i/api${route}?${params}`, {
    headers: {
      authorization: `Bearer ${BEARER}`,
      "x-csrf-token": cookies.ct0,
      cookie: `auth_token=${cookies.auth_token}; ct0=${cookies.ct0}`,
      "x-client-transaction-id": transactionId,
      "x-twitter-auth-type": "OAuth2Session",
      "x-twitter-active-user": "yes",
      "x-twitter-client-language": "en",
      accept: "*/*",
      referer: "https://x.com/search",
      "user-agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    },
  });
  const body = await response.text();
  if (response.status !== 200) {
    throw new Error(`HTTP ${response.status}: ${body.slice(0, 200)}`);
  }
  if (body.includes("AuthorizationError") || body.includes("temporarily locked")) {
    throw new Error(`X rejected the request: ${body.slice(0, 200)}`);
  }
  return JSON.parse(body);
}

const document = await fetchXDocument();
const transaction = await ClientTransaction.create(document);
const seen = new Set();
const tweets = [];
for (const query of QUERIES) {
  const payload = await fetchPage(transaction, query);
  for (const tweet of extractTweets(payload)) {
    if (!tweet.id || seen.has(tweet.id)) continue;
    seen.add(tweet.id);
    tweets.push(tweet);
  }
}

fs.mkdirSync(path.dirname(out), { recursive: true });
fs.writeFileSync(out, JSON.stringify({ since, count: tweets.length, tweets }, null, 1));
console.log(`wrote ${tweets.length} tweets since ${since} -> ${out}`);
