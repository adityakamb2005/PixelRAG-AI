import { createRequire } from "node:module";
import { expect, it } from "vitest";

const require = createRequire(import.meta.url);

it.each(["eslint", "@eslint/config-array", "@typescript-eslint/typescript-estree"])(
  "preserves the named minimatch API and glob semantics used by %s",
  (consumer) => {
    const fromConsumer = createRequire(require.resolve(consumer));
    const { minimatch, Minimatch } = fromConsumer("minimatch");
    expect(minimatch("src/.hidden/viewer.tsx", "**/*.{ts,tsx}", { dot: true })).toBe(true);
    expect(minimatch("src/viewer.js", "**/*.{ts,tsx}")).toBe(false);
    const include = new Minimatch("**/*.tsx", { dot: true });
    expect(include.match("components/pdf-viewer.tsx")).toBe(true);
    expect(include.match("components/pdf-viewer.ts")).toBe(false);
    const exclude = new Minimatch("!**/*.test.ts");
    expect(exclude.match("src/viewer.ts")).toBe(true);
    expect(exclude.match("src/viewer.test.ts")).toBe(false);
    expect(Array.isArray(include.set)).toBe(true);
  },
);

it("preserves callable CommonJS minimatch for legacy consumers instead of overriding every branch", () => {
  const next = createRequire(require.resolve("eslint-config-next"));
  const reactPlugin = createRequire(next.resolve("eslint-plugin-react"));
  const redocly = createRequire(require.resolve("@redocly/openapi-core"));
  for (const legacy of [reactPlugin("minimatch"), redocly("minimatch")]) {
    expect(typeof legacy).toBe("function");
    expect(legacy("components/pdf-viewer.tsx", "**/*.tsx")).toBe(true);
    expect(legacy("components/pdf-viewer.ts", "**/*.tsx")).toBe(false);
  }
});
