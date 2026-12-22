import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

const apiSource = readFileSync(new URL("./api.ts", import.meta.url), "utf8");

describe("api timeout copy & budget alignment", () => {
  it("uses a provider-neutral timeout message without mentioning Ollama or Groq", () => {
    assert.match(
      apiSource,
      /The analysis request timed out\. Please retry in a moment\./
    );
    assert.doesNotMatch(apiSource, /Ensure Ollama is running/i);
  });

  it("keeps frontend timeout strictly above the default 240s backend deadline", () => {
    const match = apiSource.match(/const ANALYZE_TIMEOUT_MS\s*=\s*([0-9_]+);/);
    assert.ok(match, "ANALYZE_TIMEOUT_MS constant must be defined");
    const timeoutMs = Number(match[1].replaceAll("_", ""));
    assert.ok(timeoutMs > 240_000, `Expected >240000ms, got ${timeoutMs}ms`);
  });
});
