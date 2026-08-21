import { describe, expect, test } from "bun:test";

import { assertSmokeAnswer, buildSmokeCases } from "./smoke-platform-scenario";

describe("platform real smoke script contract", () => {
  test("covers all three production RAG engines", () => {
    const cases = buildSmokeCases();

    expect(cases.map((item) => item.engine)).toEqual(["Gbrain", "Naive RAG", "GraphRAG"]);
    expect(cases.every((item) => item.fileName.length > 0)).toBe(true);
    expect(cases.every((item) => item.expectedAnswerHit.length > 0)).toBe(true);
  });

  test("requires real answer hits and citations", () => {
    expect(() => assertSmokeAnswer({
      engine: "Naive RAG",
      expectedAnswerHit: "680",
      response: {
        answer: {
          engine: "Naive RAG",
          text: "住宿标准为 680 元。",
          citations: [{ excerpt: "一线城市住宿标准为 680 元。" }]
        }
      }
    })).not.toThrow();

    expect(() => assertSmokeAnswer({
      engine: "GraphRAG",
      expectedAnswerHit: "集成风险",
      response: {
        answer: {
          engine: "GraphRAG",
          text: "未召回结果。",
          citations: []
        }
      }
    })).toThrow("GraphRAG smoke did not return citations");
  });
});
