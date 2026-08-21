import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { NanoBrainError } from './sources';
import { embedTexts } from './embeddings';

const FAKE_API_KEY = 'sk-test-secret-should-never-be-logged';

let originalFetch: typeof fetch;
let originalSetTimeout: typeof setTimeout;
let originalEnv: Record<string, string | undefined>;
let warnLines: string[];
let errorLines: string[];
let originalWarn: typeof console.warn;
let originalError: typeof console.error;

beforeEach(() => {
  originalFetch = globalThis.fetch;
  originalSetTimeout = globalThis.setTimeout;
  originalEnv = {
    EMBEDDING_PROVIDER: process.env.EMBEDDING_PROVIDER,
    EMBEDDING_BASE_URL: process.env.EMBEDDING_BASE_URL,
    EMBEDDING_API_KEY: process.env.EMBEDDING_API_KEY,
    EMBEDDING_MODEL: process.env.EMBEDDING_MODEL,
  };
  process.env.EMBEDDING_PROVIDER = 'openai-compatible';
  process.env.EMBEDDING_BASE_URL = 'http://mock-embedding.invalid';
  process.env.EMBEDDING_API_KEY = FAKE_API_KEY;
  process.env.EMBEDDING_MODEL = 'mock-model';

  // 跳过真实退避等待，让重试测试在毫秒级完成。
  // @ts-expect-error 测试内覆盖计时器，非生产代码改动
  globalThis.setTimeout = (fn: () => void) => {
    fn();
    return 0 as unknown as ReturnType<typeof setTimeout>;
  };

  warnLines = [];
  errorLines = [];
  originalWarn = console.warn;
  originalError = console.error;
  console.warn = (...args: unknown[]) => {
    warnLines.push(args.map(String).join(' '));
  };
  console.error = (...args: unknown[]) => {
    errorLines.push(args.map(String).join(' '));
  };
});

afterEach(() => {
  globalThis.fetch = originalFetch;
  globalThis.setTimeout = originalSetTimeout;
  console.warn = originalWarn;
  console.error = originalError;
  for (const [key, value] of Object.entries(originalEnv)) {
    if (value === undefined) delete process.env[key];
    else process.env[key] = value;
  }
});

function makeTimeoutError(): DOMException {
  return new DOMException('The operation was aborted due to timeout', 'TimeoutError');
}

describe('embedTexts timeout retry + 结构化日志 (#9)', () => {
  test('AbortSignal 超时（TimeoutError）会命中现有网络错误重试通道，而非被当成不可重试错误', async () => {
    let callCount = 0;
    globalThis.fetch = (async () => {
      callCount += 1;
      throw makeTimeoutError();
    }) as unknown as typeof fetch;

    await expect(embedTexts(['hello world'], 'search')).rejects.toBeInstanceOf(NanoBrainError);
    // 5 次有界重试全部命中同一 timeout 通道，证明 timeout 已被 I69-G3 的重试覆盖。
    expect(callCount).toBe(5);
  });

  test('每次重试都记录结构化日志：调用场景 + 第几次重试 + 目标条数', async () => {
    globalThis.fetch = (async () => {
      throw makeTimeoutError();
    }) as unknown as typeof fetch;

    await expect(embedTexts(['a', 'b', 'c'], 'search')).rejects.toBeInstanceOf(NanoBrainError);

    expect(warnLines.length).toBeGreaterThan(0);
    for (const line of warnLines) {
      expect(line).toContain('context=search');
      expect(line).toContain('textCount=3');
    }
    expect(warnLines.some((line) => line.includes('attempt=1'))).toBe(true);
    expect(warnLines.some((line) => line.includes('attempt=4'))).toBe(true);
  });

  test('最终放弃时记录带上下文的失败日志，且不同调用场景标签不同', async () => {
    globalThis.fetch = (async () => {
      throw makeTimeoutError();
    }) as unknown as typeof fetch;

    await expect(embedTexts(['x'], 'dream-refresh-embeddings')).rejects.toBeInstanceOf(NanoBrainError);

    expect(errorLines.length).toBeGreaterThan(0);
    expect(errorLines.some((line) => line.includes('context=dream-refresh-embeddings'))).toBe(true);
    expect(errorLines.some((line) => line.includes('attempts=5'))).toBe(true);
  });

  test('日志中绝不包含 embedding API key（禁泄密）', async () => {
    globalThis.fetch = (async () => {
      throw makeTimeoutError();
    }) as unknown as typeof fetch;

    await expect(embedTexts(['secret-check'], 'chunk-index')).rejects.toBeInstanceOf(NanoBrainError);

    const allLines = [...warnLines, ...errorLines].join('\n');
    expect(allLines.includes(FAKE_API_KEY)).toBe(false);
  });
});
