/**
 * Report Writer v2's optional web search: the form, its checks and what the normalize
 * run sends. The API (api/routers/report_writer_v2.py, /run with `web_research`) checks
 * the same again, runs the search with the normalize stage and adds its findings as one
 * more normalized source.
 */

export const MAX_WEB_DOMAINS = 10;
export const MIN_WEB_INSTRUCTIONS = 10;
export const MAX_WEB_INSTRUCTIONS = 2000;

export interface WebResearchSettings {
  enabled: boolean;
  mode: string | null;
  allowed_domains: string[];
  max_domains: number;
  max_searches: number;
  max_sources: number;
}

/** The web search of an example (its web_research.json), as the API lists it. */
export interface ExampleWebResearch {
  instructions: string;
  domains: string[];
  output_language?: string | null;
  search_language?: string | null;
  source_class?: "primary" | "secondary";
}

/** The form: off by default; an example fills the domains and instructions. */
export interface WebSearchForm {
  on: boolean;
  domains: string;
  instructions: string;
  outputLanguage: string | null;
  /** Language of the search queries, e.g. "fi" for Finnish sites; null lets the model pick. */
  searchLanguage: string | null;
  /** How the report treats the web document, like an uploaded file's class. */
  sourceClass: "primary" | "secondary";
}

export const EMPTY_WEB_SEARCH: WebSearchForm = {
  on: false,
  domains: "",
  instructions: "",
  outputLanguage: null,
  searchLanguage: null,
  sourceClass: "secondary",
};

/** The form for an example: its settings filled in and ready to run, still off. */
export function webSearchFromExample(
  web: ExampleWebResearch | null | undefined,
): WebSearchForm {
  if (!web) return EMPTY_WEB_SEARCH;
  return {
    on: false,
    domains: web.domains.join(", "),
    instructions: web.instructions,
    outputLanguage: web.output_language ?? null,
    searchLanguage: web.search_language ?? null,
    sourceClass: web.source_class ?? "secondary",
  };
}

/** The `web_research` field of a normalize run, or null when the search is off. */
export function webSearchPayload(form: WebSearchForm): string | null {
  if (!form.on) return null;
  return JSON.stringify({
    instructions: form.instructions.trim(),
    domains: parseDomains(form.domains),
    source_class: form.sourceClass,
    ...(form.outputLanguage ? { output_language: form.outputLanguage } : {}),
    ...(form.searchLanguage ? { search_language: form.searchLanguage } : {}),
  });
}

const DOMAIN =
  /^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$/;

/** `https://www.Kela.fi/x` -> `kela.fi`, as gaik's ResearchRequest cleans a domain. */
export function cleanDomain(value: string): string {
  let text = value.trim().toLowerCase();
  if (text.includes("://")) text = text.split("://")[1];
  text = text
    .split("/")[0]
    .split(":")[0]
    .replace(/^\.+|\.+$/g, "");
  return text.startsWith("www.") ? text.slice(4) : text;
}

/** Domains from text separated by commas, spaces or lines, cleaned and deduplicated. */
export function parseDomains(text: string): string[] {
  const out: string[] = [];
  for (const part of text.split(/[\s,;]+/)) {
    const domain = cleanDomain(part);
    if (domain && !out.includes(domain)) out.push(domain);
  }
  return out;
}

function inAllowed(domain: string, allowed: string[]): boolean {
  return (
    allowed.length === 0 ||
    allowed.some((a) => domain === a || domain.endsWith(`.${a}`))
  );
}

/** What is wrong with the form, or null when it can be sent. */
export function webSearchProblem(
  domainsText: string,
  instructions: string,
  allowed: string[] = [],
): string | null {
  const domains = parseDomains(domainsText);
  if (domains.length === 0)
    return "Give at least one domain to search, such as kela.fi.";
  if (domains.length > MAX_WEB_DOMAINS)
    return `Give at most ${MAX_WEB_DOMAINS} domains.`;
  const bad = domains.filter((d) => !DOMAIN.test(d));
  if (bad.length) return `Not a domain: ${bad.join(", ")}`;
  const refused = domains.filter((d) => !inAllowed(d, allowed));
  if (refused.length)
    return `This demo can search only ${allowed.join(", ")}; not ${refused.join(", ")}.`;
  const text = instructions.trim();
  if (text.length < MIN_WEB_INSTRUCTIONS)
    return "Say what information to look for (at least a short sentence).";
  if (text.length > MAX_WEB_INSTRUCTIONS)
    return `Keep the instructions under ${MAX_WEB_INSTRUCTIONS} characters.`;
  return null;
}
