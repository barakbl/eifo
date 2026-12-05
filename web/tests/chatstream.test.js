import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { ApiError, setCsrfToken } from "../js/api.js";
import { createSseParser, streamRecipe, streamRefine, streamTurn } from "../js/chatstream.js";

const FRAMES =
  ": keep-alive\n\n" +
  'event: turn\ndata: {"conversation_id": 7}\n\n' +
  ": keep-alive\n\n" +
  'event: text\ndata: {"text": "שלום 🎬", "kind": "heading"}\n\n' +
  'event: done\ndata: {"outcome": "ok"}\n\n';

function collect(chunks) {
  const out = [];
  const parser = createSseParser((e) => out.push(e));
  for (const chunk of chunks) parser.push(chunk);
  parser.end();
  return out;
}

const EXPECTED = [
  { event: "turn", data: { conversation_id: 7 } },
  { event: "text", data: { text: "שלום 🎬", kind: "heading" } },
  { event: "done", data: { outcome: "ok" } },
];

describe("createSseParser", () => {
  it("parses whole frames and ignores keep-alives", () => {
    assert.deepEqual(collect([FRAMES]), EXPECTED);
  });

  it("survives a split at every offset", () => {
    for (let i = 0; i <= FRAMES.length; i++) {
      assert.deepEqual(collect([FRAMES.slice(0, i), FRAMES.slice(i)]), EXPECTED, `split ${i}`);
    }
  });

  it("handles CRLF, even split between CR and LF", () => {
    const crlf = FRAMES.replaceAll("\n", "\r\n");
    assert.deepEqual(collect([crlf]), EXPECTED);
    for (let i = 0; i <= crlf.length; i++) {
      assert.deepEqual(collect([crlf.slice(0, i), crlf.slice(i)]), EXPECTED, `split ${i}`);
    }
  });

  it("drops malformed JSON and passes unknown events through", () => {
    const out = collect(["event: text\ndata: {nope\n\n", 'event: queue\ndata: {"position": 2}\n\n']);
    assert.deepEqual(out, [{ event: "queue", data: { position: 2 } }]);
  });
});

function sseResponse(bytes, { chunk = 5 } = {}) {
  let offset = 0;
  return {
    ok: true,
    status: 200,
    body: {
      getReader() {
        return {
          async read() {
            if (offset >= bytes.length) return { done: true };
            const value = bytes.slice(offset, offset + chunk);
            offset += chunk;
            return { done: false, value };
          },
          async cancel() {},
        };
      },
    },
  };
}

describe("streamTurn", () => {
  it("decodes multi-byte characters split across chunks and sends the CSRF header", async () => {
    setCsrfToken("tok");
    let seen;
    const fetchImpl = async (url, init) => {
      seen = { url, init };
      return sseResponse(new TextEncoder().encode(FRAMES), { chunk: 3 });
    };
    const out = [];
    for await (const item of streamTurn({ message: "hi", fetchImpl })) out.push(item);

    assert.deepEqual(out, EXPECTED);
    assert.equal(seen.url, "/api/v1/me/chat/turns");
    assert.equal(seen.init.method, "POST");
    assert.equal(seen.init.headers["X-CSRF-Token"], "tok");
    assert.equal(JSON.parse(seen.init.body).message, "hi");
  });

  it("throws ApiError on a non-ok response", async () => {
    const fetchImpl = async () => ({
      ok: false,
      status: 429,
      json: async () => ({ title: "slow down" }),
    });
    await assert.rejects(
      async () => {
        for await (const _ of streamTurn({ message: "hi", fetchImpl })) void _;
      },
      (error) => error instanceof ApiError && error.status === 429,
    );
  });

  it("ends quietly on abort and passes the signal to fetch", async () => {
    const controller = new AbortController();
    let received;
    const fetchImpl = async (_url, init) => {
      received = init.signal;
      return {
        ok: true,
        status: 200,
        body: {
          getReader: () => ({
            read: () =>
              new Promise((_resolve, reject) => {
                init.signal.addEventListener("abort", () =>
                  reject(Object.assign(new Error("aborted"), { name: "AbortError" })),
                );
              }),
            cancel: async () => {},
          }),
        },
      };
    };
    const pending = (async () => {
      const out = [];
      for await (const item of streamTurn({ message: "hi", signal: controller.signal, fetchImpl })) {
        out.push(item);
      }
      return out;
    })();
    await new Promise((r) => setTimeout(r, 10));
    controller.abort();

    assert.deepEqual(await pending, []);
    assert.equal(received, controller.signal);
  });
});

describe("streamRecipe and streamRefine", () => {
  it("post a starter key and a refine chip to their own routes", async () => {
    setCsrfToken("tok");
    const seen = [];
    const fetchImpl = async (url, init) => {
      seen.push({ url, body: JSON.parse(init.body), csrf: init.headers["X-CSRF-Token"] });
      return sseResponse(new TextEncoder().encode(FRAMES), { chunk: 7 });
    };

    const first = [];
    for await (const item of streamRecipe({
      key: "short_comedies",
      conversationId: 7,
      lang: "he",
      fetchImpl,
    })) {
      first.push(item);
    }
    for await (const _ of streamRefine({
      conversationId: 7,
      tool: "search_titles",
      args: { type: "movie" },
      label: "Only movies",
      fetchImpl,
    })) {
      void _;
    }

    assert.deepEqual(first, EXPECTED);
    assert.equal(seen[0].url, "/api/v1/me/chat/recipes/short_comedies");
    assert.deepEqual(seen[0].body, { conversation_id: 7, lang: "he" });
    assert.equal(seen[1].url, "/api/v1/me/chat/refine");
    assert.deepEqual(seen[1].body, {
      conversation_id: 7,
      tool: "search_titles",
      args: { type: "movie" },
      label: "Only movies",
    });
    assert.equal(seen[1].csrf, "tok");
  });

  it("throws ApiError on a non-ok response", async () => {
    const fetchImpl = async () => ({
      ok: false,
      status: 404,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => ({ detail: "No such starter" }),
      text: async () => "",
    });
    await assert.rejects(
      async () => {
        for await (const _ of streamRecipe({ key: "nope", fetchImpl })) void _;
      },
      (error) => error instanceof ApiError && error.status === 404,
    );
  });
});
