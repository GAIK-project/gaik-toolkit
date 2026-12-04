# Documentation Website Reference

The docs site lives in `guidance_layer/website/` (Fumadocs on Next.js; versions in its
`package.json`) and is published to https://gaik-project.github.io/gaik-toolkit/.
`guidance_layer/website/README.md` has the commands, the editing guide and the Pages CMS
setup; this file keeps what is easy to get wrong.

## Commands

```bash
cd guidance_layer/website
pnpm install    # pnpm, not bun: a bun install adds a second lockfile
pnpm dev        # http://localhost:3000/gaik-toolkit/ (the base path applies in dev too)
pnpm build      # static export to ./out
pnpm preview    # LOCAL_PREVIEW=1 build without the base path, served from ./out
```

## Pages and links

- `content/docs/<path>.mdx` is served at `/gaik-toolkit/<path>/`, with no `docs` segment; a
  folder's `index.mdx` is the folder's URL. Link between pages with site paths such as
  `/toolkit/software-components`; the base path is added for you.
- Each folder's `meta.json` lists its pages in navigation order and is the source of
  truth for what exists. A new page that is not in its folder's `meta.json` does not
  appear in the navigation, and the entry must equal the file name without `.mdx`.
- Use-case and evaluation pages also have an overview (`use-cases/index.mdx`,
  `evaluation-layer/index.mdx`) that lists every page; the create-usecase-description and
  create-evaluations skills update them.
- Mermaid diagrams are enabled in `source.config.ts`.

## Deployment

`.github/workflows/pages.yml` publishes on every push to `main` that touches
`guidance_layer/website/`; `docs-site.yml` builds the site on such a pull request, so a
broken build fails there first.
