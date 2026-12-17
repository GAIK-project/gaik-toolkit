import { describe, expect, test } from "bun:test";
import {
  cleanDomain,
  parseDomains,
  EMPTY_WEB_SEARCH,
  webSearchFromExample,
  webSearchPayload,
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

  test("an example fills the form but leaves the search off", () => {
    const form = webSearchFromExample({
      instructions: "Find guidance on load testing on AWS.",
      domains: ["docs.aws.amazon.com", "graphql.org"],
      output_language: "English",
    });
    expect(form.on).toBe(false);
    expect(form.sourceClass).toBe("secondary");
    expect(form.domains).toBe("docs.aws.amazon.com, graphql.org");
    expect(webSearchProblem(form.domains, form.instructions)).toBe(null);
    expect(webSearchFromExample(null)).toEqual(EMPTY_WEB_SEARCH);
  });

  test("a normalize run sends the search only when it is on", () => {
    const form = {
      on: false,
      domains: "https://www.kela.fi/x, stat.fi",
      instructions: "  Who can get housing allowance?  ",
      outputLanguage: null,
      searchLanguage: "fi",
      sourceClass: "primary" as const,
    };
    expect(webSearchPayload(form)).toBe(null);
    expect(JSON.parse(webSearchPayload({ ...form, on: true })!)).toEqual({
      instructions: "Who can get housing allowance?",
      domains: ["kela.fi", "stat.fi"],
      source_class: "primary",
      search_language: "fi",
    });
  });
});
