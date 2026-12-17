/**
 * Report Writer v2's optional web source: the form's checks and the result it adds.
 * The API (api/routers/report_writer_v2.py, /web-research) checks the same again.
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

export interface WebResearchResult {
  file_name: string;
  markdown: string;
  findings: number;
  verified: number;
  unverified: number;
  sources: { url: string; title: string | null; available: boolean }[];
  queries: string[];
  warnings: string[];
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

/** A file name for the result that no listed source already has. */
export function uniqueName(name: string, taken: string[]): string {
  if (!taken.includes(name)) return name;
  const dot = name.lastIndexOf(".");
  const stem = dot > 0 ? name.slice(0, dot) : name;
  const ext = dot > 0 ? name.slice(dot) : "";
  for (let i = 2; ; i++) {
    const candidate = `${stem}_${i}${ext}`;
    if (!taken.includes(candidate)) return candidate;
  }
}
