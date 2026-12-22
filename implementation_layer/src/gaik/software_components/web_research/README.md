# Web Research

Answers a research question from the web and returns a document in which every
quote was found, by code, on the page it cites. Use it on its own (a research
document in Markdown, Word or JSON) or as an extra source for the Report Writer.

```bash
pip install "gaik[web-research]"                    # searxng and openai modes
pip install "gaik[web-research,llm-anthropic]"      # also claude mode
```

## How it works

You describe **what to find** and **where to look** (domains, country, language,
time range, pages that must be read). One of three modes finds the pages:

| Mode | Who searches | Needs |
| --- | --- | --- |
| `searxng` | Any gaik model (Claude, GPT, Gemini, Aitta ...) runs a search, read, finish loop | A SearXNG instance (`SEARXNG_URL`) and any gaik provider |
| `openai` | OpenAI's native `web_search` tool in the Responses API | Provider `openai` (or `azure`, where the tenant allows web search) |
| `claude` | Claude's native `web_search` and `web_fetch` tools | Provider `anthropic` or `anthropic_foundry` |

Whatever the mode, gaik then does the same three steps:

1. **Fetch** every cited page itself with `WebScraper`, inside the request's domains
   (public addresses only, robots.txt obeyed). Cited PDFs are read with PyMuPDF.
2. **Verify** each quote against the page text in code. The match ignores case,
   spacing, punctuation and typographic quotes, but the words must stand in the
   page in that order. A quote that is not found is marked `not_found`; a page that
   could not be read, `page_unavailable`.
3. **Write** the findings from verified quotes only. Every finding lists the quotes
   it rests on; a finding the model writes without one is dropped.

So the three modes return the same document to the same standard and differ only
in how they find pages. Claims that failed the check appear under "Not verified"
in the stand-alone document and never in the Report Writer source.

## Quick start

```python
from gaik.software_components.llm import get_llm_config
from gaik.software_components.web_research import ResearchRequest, WebResearcher

request = ResearchRequest(
    instructions="Who can get Kela's general housing allowance, and how is it applied for?",
    domains=["kela.fi"],
    country="FI",
)

# Any gaik model searching through SearXNG
researcher = WebResearcher(
    get_llm_config("anthropic"),
    mode="searxng",
    model="claude-sonnet-5-6",
    searxng_url="http://localhost:8888",
)
# Or a provider's own web search:
# researcher = WebResearcher(get_llm_config("openai"), mode="openai")
# researcher = WebResearcher(get_llm_config("anthropic"), mode="claude")

result = researcher.run(request, on_event=lambda kind, detail: print(kind, detail))
print(result.to_markdown())
```

A free-text prompt works too: `researcher.run("Search kela.fi for ...")` turns it
into a `ResearchRequest` with one model call (`researcher.parse_prompt(...)` does
that step alone, so you can check the fields first).

## The request

| Field | Default | Meaning |
| --- | --- | --- |
| `instructions` | required | What to find out, in plain language. |
| `domains` | `[]` | Sites to search and read; `kela.fi` also covers `www.kela.fi`. Required unless `urls` are given or `allow_any_domain=True`. |
| `urls` | `[]` | Pages that are read in any case; their hosts join `domains`. |
| `country`, `city`, `region`, `timezone` | none | Location for the native modes; `country` is a two-letter code. |
| `search_language` | none | Language of the search results (`fi`, `en`). |
| `output_language` | the instructions' | Language of the document. |
| `time_range` | none | `day`, `week`, `month` or `year`. |
| `max_searches` | 5 | Most searches one run makes. |
| `max_sources` | 8 | Most pages one run reads and cites. |
| `allow_any_domain` | `False` | Search the whole public web. |

## The result

`run()` returns a `WebResearchResult`:

| Method | Gives |
| --- | --- |
| `to_markdown()` | The full document: summary, findings with quotes and `[n]` citations, what the sources did not answer, where they disagree, the claims that were not verified, the sources and notes. |
| `to_source_document()` / `save_source_document(dir)` | One concise Markdown file of the verified findings only, made to be one more source file in a report. |
| `save_sources(dir)` | One Markdown file per cited page with its verified passages, and a `web_sources.json` manifest. |
| `to_docx(path)` | The document as Word (needs `pypandoc` and Pandoc). |
| `save(path)` / `load(path)` | JSON (`.json`) or the Markdown document (other suffixes). |
| `to_model_text()` | The verified findings as text for another prompt. |

`result.evidence` holds every quote with its status, `result.sources` the pages,
`result.queries` the searches, `result.draft_answer` a native mode's own answer
(kept for comparison, not used in the document), `result.warnings` what went
wrong along the way (an engine that did not answer, a page that could not be
read) and `result.usage` the token and search counts.

## With the Report Writer

The research document is a source file like any other:

```python
from gaik.software_modules.report_writer import ReportSpec

path = result.save_source_document("inputs/")    # inputs/web_research_<title>.md
spec = ReportSpec.load("report_spec.json")
spec.sources.setdefault("secondary", []).append(path)
```

Put it in `secondary` (background) unless the web pages are your main evidence.
The Knowledge Curator checks its quotes against this file the same way as any
other source, and the report cites the file; the file in turn names the URLs.
`save_sources()` gives one file per page instead, when the report should cite
each page separately.

To run the search as part of normalization instead, as the demo's Report Writer v2
does, add the document to the normalized sources after `writer.normalize(...)`:

```python
from gaik.software_components.source_normalizer import NormalizedSource, NormalizedSources
from gaik.software_components.source_normalizer.models import source_id

sources = NormalizedSources.load(workspace / "normalized")
name = result.source_document_name()
sources.sources.append(NormalizedSource(
    id=source_id(len(sources.sources) + 1, name), file=name, source_class="secondary",
    source_type="web", tool="WebResearcher", text=result.to_source_document(),
))
sources.save(workspace / "normalized")      # then writer.curate(...) as usual
```

## Setting up SearXNG

`searxng` mode needs a SearXNG instance that answers JSON. A ready setup is in
[`examples/software_components/web_research/searxng/`](../../../../examples/software_components/web_research/searxng/):

```bash
cd implementation_layer/examples/software_components/web_research/searxng
echo "SEARXNG_SECRET=$(python -c 'import secrets; print(secrets.token_hex(32))')" > .env
docker compose up -d
curl "http://localhost:8888/search?q=kela&format=json"   # 200 and JSON
export SEARXNG_URL=http://localhost:8888
```

What matters in SearXNG's `settings.yml` if you run your own:

- `search.formats` must include `json`. Without it SearXNG answers **403** and gaik
  raises `SearXNGError` saying so.
- `server.secret_key` must not be the template's `ultrasecretkey`: recent SearXNG
  images refuse to start with it (the container restarts in a loop; `docker logs
  searxng` says `server.secret_key is not changed`). Set it, or `SEARXNG_SECRET`.
- `server.limiter: false` is fine for an instance only gaik uses on the same
  machine or network. A public instance needs the limiter and Valkey.
- Bind it to `127.0.0.1` or a private network: an open SearXNG is an open search proxy.

Engines: SearXNG asks many search engines and most of them by reading their public
result pages. Under load some answer with a rate limit or a CAPTCHA and are
suspended for a while; gaik lists them in `result.warnings` ("SearXNG engines that
did not answer: ..."). Some engines' terms do not allow this use, so choose the
engines for a production deployment deliberately. Not every engine honours
`site:`; gaik sends one `site:` query per domain (up to three domains) and also
filters the results by domain itself.

`SearXNGClient` can be used on its own for plain search results:

```python
from gaik.software_components.web_research import SearXNGClient

with SearXNGClient("http://localhost:8888") as searx:
    page = searx.search("asumistuki site:kela.fi", language="fi")
    for hit in page.hits:
        print(hit.title, hit.url)
```

## Native modes

- **openai** sends one Responses API call with `web_search`, the domains as
  `filters.allowed_domains` (up to 100) and the location as `user_location`.
  `native_options` passes extra arguments, for example
  `{"reasoning": {"effort": "low"}}`, or `{"tool_type": "web_search_preview"}` for a
  deployment that names the tool that way. On Azure, web search depends on the
  tenant: an administrator can turn it off, and the data may leave Azure's
  compliance boundary.
- **claude** sends one Messages call with `web_search` and, unless
  `use_web_fetch=False`, `web_fetch`. The Claude API gets the dynamic-filtering
  tool versions (`web_search_20260318`, `web_fetch_20260318`); Foundry gets
  `web_search_20250305` and `web_fetch_20250910`. A paused turn is resumed up to
  four times. Claims come from the answer's citations, whose quoted text the API
  copies from the page. `web_fetch` text is used only for a page gaik's own
  fetch cannot read, and the result says so in its warnings.

## Cost and calls

| Mode | Model calls per run |
| --- | --- |
| `searxng` | one per loop step, one per page read, one to write, plus one per unverified claim when `grounding=True` |
| `openai`, `claude` | one or two search calls (a paused Claude turn adds one), one to write, plus grounding |

The live check on Kela's housing allowance took 30 to 40 seconds a mode, 4 to 5
model calls with small budgets and `grounding=False`. Search calls of the native
modes are billed per search on top of tokens. `grounding=False` saves the extra
call per unverified claim; `support_config` lets a cheaper model do the checking
and writing.

## Safety

- Reads stay inside the request's domains: the loop reads only URLs from its own
  results or `urls`, native citations outside the domains are dropped, and
  `WebScraper` checks every redirect again. Private and local addresses are refused.
- The SearXNG URL comes from your code or `SEARXNG_URL`, never from a request.
- Page text reaches a model inside `<source_material>` blocks marked as data. The
  loop can only search, read and finish within its budget.
- A quote shows that the page says it, not that the page is right: the document
  keeps every source visible.
- Instructions and queries go to the search service of the mode: SearXNG's engines,
  OpenAI or Anthropic. Keep confidential text out of the instructions.

## Testing

```bash
uv run pytest implementation_layer/unit_tests/test_web_research.py      # offline
# live, real model calls:
cd implementation_layer/examples/software_components/web_research
uv run python web_research_live_check.py --searxng-url http://localhost:8888
```
