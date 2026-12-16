/// <reference types="node" />
/**
 * Static guards for problems found in the page review.
 * - Every CSS custom property a component reads must be defined. An undefined
 *   token silently falls back: Business Lab used `var(--bg, #f9fafb)` and
 *   rendered as a white page inside the dark app.
 * - Every key shipped with an English `defaultValue` needs an Arabic string,
 *   or Arabic users see English (e.g. AgentOS "no active project …").
 */
import { describe, it, expect } from "vitest";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const ROOT = join(process.cwd(), "src", "renderer");

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((name: string) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return name === "__tests__" ? [] : walk(p);
    return /\.(css|tsx?)$/.test(name) && !/\.test\.tsx?$/.test(name) ? [p] : [];
  });
}

const sources: Record<string, string> = Object.fromEntries(
  walk(ROOT).map(f => [relative(ROOT, f), readFileSync(f, "utf8")]),
);
const arDir = join(ROOT, "locales", "ar");
const arLocales: Record<string, unknown>[] = readdirSync(arDir).map(
  (f: string) => JSON.parse(readFileSync(join(arDir, f), "utf8")) as Record<string, unknown>,
);

describe("design tokens", () => {
  it("only reads CSS variables that are defined", () => {
    const defined = new Set<string>();
    for (const s of Object.values(sources)) {
      for (const m of s.matchAll(/(--[a-zA-Z0-9-]+)\s*:/g)) defined.add(m[1]);
      for (const m of s.matchAll(/["'](--[a-zA-Z0-9-]+)["']/g)) defined.add(m[1]);
    }
    const missing = new Set<string>();
    for (const [file, s] of Object.entries(sources)) {
      for (const m of s.matchAll(/var\((--[a-zA-Z0-9-]+)/g)) {
        if (!defined.has(m[1])) missing.add(`${file}: ${m[1]}`);
      }
    }
    expect([...missing]).toEqual([]);
  });
});

describe("arabic copy", () => {
  it("has an Arabic string for every key the code ships with an English fallback", () => {
    const ar = new Set<string>();
    const flatten = (o: Record<string, unknown>, p = "") => {
      for (const [k, v] of Object.entries(o)) {
        if (v && typeof v === "object") flatten(v as Record<string, unknown>, `${p}${k}.`);
        else { ar.add(`${p}${k}`); ar.add(`${p}${k}`.replace(/_(zero|one|two|few|many|other)$/, "")); }
      }
    };
    arLocales.forEach(o => flatten(o));
    const missing: string[] = [];
    for (const [file, s] of Object.entries(sources)) {
      if (!/\.tsx?$/.test(file)) continue;
      for (const m of s.matchAll(/\bt\(\s*"([a-zA-Z0-9_.:]+)"\s*,\s*\{[^}]*defaultValue:\s*"([^"]*[A-Za-z]{3,}[^"]*)"/g)) {
        const key = m[1].split(":").pop() as string;
        if (!ar.has(key)) missing.push(`${file}: ${key}`);
      }
    }
    expect(missing).toEqual([]);
  });
});
