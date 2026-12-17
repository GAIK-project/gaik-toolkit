import { describe, expect, test } from "bun:test";
import {
  cleanDomain,
  parseDomains,
  uniqueName,
  webSearchProblem,
} from "./web-research";

describe("web research form", () => {
  test("domains are cleaned like gaik cleans them", () => {
    expect(cleanDomain("https://www.Kela.fi/asumistuki")).toBe("kela.fi");
    expect(parseDomains("kela.fi, www.kela.fi\nstat.fi")).toEqual([
      "kela.fi",
      "stat.fi",
    ]);
  });

  test("off until domains and instructions are given", () => {
    expect(webSearchProblem("", "Who can get housing allowance?")).toMatch(
      /at least one domain/,
    );
    expect(webSearchProblem("kela.fi", "short")).toMatch(/what information/);
    expect(webSearchProblem("not a domain", "Who can get it at all?")).toMatch(
      /Not a domain/,
    );
    expect(webSearchProblem("kela.fi", "Who can get housing allowance?")).toBe(
      null,
    );
  });

  test("the deployment's allowed domains bound the search", () => {
    const allowed = ["kela.fi"];
    expect(
      webSearchProblem(
        "www.kela.fi",
        "Who can get housing allowance?",
        allowed,
      ),
    ).toBe(null);
    expect(
      webSearchProblem(
        "example.com",
        "Who can get housing allowance?",
        allowed,
      ),
    ).toMatch(/only kela.fi/);
  });

  test("a second result gets its own file name", () => {
    expect(uniqueName("web.md", ["web.md", "web_2.md"])).toBe("web_3.md");
    expect(uniqueName("web.md", [])).toBe("web.md");
  });
});
