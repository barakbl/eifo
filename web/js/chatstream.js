/* The chat stream: server-sent events over a POST.
 *
 * `EventSource` cannot POST, so the answer is read from a `fetch` body. The
 * parser is a pure state machine over text, so chunk boundaries (which fall
 * anywhere, even inside a multi-byte character) are testable without a network.
 */

import { postChatRecipe, postChatRefine, postChatTurn } from "./api.js";

/**
 * Parse an SSE text stream.
 *
 * `push(text)` takes any slice of the stream; `end()` flushes a final frame
 * that lacked its blank line. Comment lines (`: keep-alive`) are skipped, and
 * a frame whose data is not JSON is dropped rather than failing the turn.
 */
export function createSseParser(onEvent) {
  let buffer = "";

  function frame(raw) {
    let event = "message";
    const data = [];
    for (const line of raw.split("\n")) {
      if (!line || line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      let value = colon === -1 ? "" : line.slice(colon + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      if (field === "event") event = value;
      else if (field === "data") data.push(value);
    }
    if (!data.length) return;
    try {
      onEvent({ event, data: JSON.parse(data.join("\n")) });
    } catch {
      // A malformed frame is skipped: one bad event must not end the turn.
    }
  }

  function drain(final) {
    buffer = buffer.replace(/\r\n?/g, "\n");
    let index;
    while ((index = buffer.indexOf("\n\n")) !== -1) {
      frame(buffer.slice(0, index));
      buffer = buffer.slice(index + 2);
    }
    if (final && buffer.trim()) frame(buffer);
    if (final) buffer = "";
  }

  return {
    push(chunk) {
      // A chunk ending in a lone "\r" may be half of "\r\n"; hold it back.
      buffer += chunk;
      if (buffer.endsWith("\r")) {
        const held = buffer.slice(0, -1);
        buffer = held;
        drain(false);
        buffer += "\r";
        return;
      }
      drain(false);
    },
    end() {
      drain(true);
    },
  };
}

/**
 * Send a message and yield `{event, data}` as the answer arrives.
 *
 * A non-OK response throws `ApiError` before anything is yielded. Aborting
 * through `signal` ends the iteration quietly: Stop is not an error.
 */
export function streamTurn({ message, conversationId, lang, signal, fetchImpl }) {
  return streamOf(
    () => postChatTurn({ message, conversationId, lang, signal }, fetchImpl),
    signal,
  );
}

/** A starter chip's events: the same shape as a turn, answered without the model. */
export function streamRecipe({ key, conversationId, lang, signal, fetchImpl }) {
  return streamOf(() => postChatRecipe({ key, conversationId, lang, signal }, fetchImpl), signal);
}

/** A refine chip's events: the result's call again, with the chip's arguments. */
export function streamRefine({ conversationId, tool, args, label, lang, signal, fetchImpl }) {
  return streamOf(
    () => postChatRefine({ conversationId, tool, args, label, lang, signal }, fetchImpl),
    signal,
  );
}

async function* streamOf(open, signal) {
  let response;
  try {
    response = await open();
  } catch (error) {
    if (error?.name === "AbortError") return;
    throw error;
  }

  const queue = [];
  const parser = createSseParser((item) => queue.push(item));
  const decoder = new TextDecoder("utf-8");
  const reader = response.body.getReader();

  try {
    for (;;) {
      let step;
      try {
        step = await reader.read();
      } catch (error) {
        if (error?.name === "AbortError" || signal?.aborted) return;
        throw error;
      }
      if (step.done) break;
      // `stream: true` keeps a character split across chunks intact.
      parser.push(decoder.decode(step.value, { stream: true }));
      while (queue.length) yield queue.shift();
    }
    parser.push(decoder.decode());
    parser.end();
    while (queue.length) yield queue.shift();
  } finally {
    try {
      await reader.cancel();
    } catch {
      // Already closed.
    }
  }
}
