# Attribution and provenance

## Derived content

Interview phase structure is informed by **system-design-primer** by Donne Martin,
licensed **CC BY 4.0** — https://github.com/donnemartin/system-design-primer

Behavioural rubric dimensions (when added) will derive from **tech-interview-handbook**
by Yangshun Tay, **MIT** — https://github.com/yangshun/tech-interview-handbook

Amazon LP question bank (when added) derives from **design-gurus/amazon-leadership-principles**,
**CC BY 4.0** — https://github.com/design-gurus/amazon-leadership-principles

## Not derived from, deliberately

The following were read as background only. No prose, rubric wording, axis names,
acronyms or per-level text is reproduced from any of them:

- Hello Interview — ToS prohibits use as groundwork for a competing product.
  Their step names and competency set are their coinage.
- ByteByteGo `system-design-101` — CC BY-**NC-ND** 4.0. Non-commercial *and* no
  derivatives; cannot even be reformatted.
- Alex Xu, *System Design Interview* Vol 1 & 2 — all rights reserved, paid product.
- DesignGurus / Grokking, Educative / "RESHADED" — vendor brands and acronyms.

What *is* used from these: facts and framework structure. The convergent core —
scope, high-level design, deep dive, trade-offs — appears in all six frameworks
surveyed and is industry-standard practice, not anyone's property. Arithmetic facts
(base62 key-space sizes, bit widths) are facts.

## Vendored browser code

The optional call view (`src/mock_interview_mcp/ui/static/`) ships a copy of **Excalidraw 0.18.0**
(MIT, https://github.com/excalidraw/excalidraw) and **React 19.3.1** (MIT, https://github.com/facebook/react),
with every package they load in the browser. Nothing is fetched at runtime: the page's
Content-Security-Policy allows requests to its own loopback origin only.

`vendor/excalidraw/` is the package's published `dist/prod`, unmodified. `vendor/deps/` is the
dependencies converted to browser ES modules by `vendor/vendor.mjs` from the versions pinned in
`vendor/package-lock.json`. The full licence text of each package is in
`vendor/THIRD-PARTY-LICENSES.txt`; packages published without one, and the fonts, are in
`vendor/UPSTREAM-LICENSES.txt`.

164 packages, by licence:

- **MIT** — `@babel/runtime` 7.29.20, `@braintree/sanitize-url` 6.0.2,
  `@excalidraw/excalidraw` 0.18.0, `@excalidraw/laser-pointer` 1.3.1,
  `@excalidraw/markdown-to-text` 0.1.2, `@excalidraw/mermaid-to-excalidraw` 1.1.2,
  `@floating-ui/core` 1.8.1, `@floating-ui/dom` 1.8.1, `@floating-ui/react-dom` 2.1.10,
  `@floating-ui/utils` 0.2.13, `@radix-ui/primitive` 1.0.0, `@radix-ui/primitive` 1.1.1,
  `@radix-ui/react-arrow` 1.1.2, `@radix-ui/react-collection` 1.0.1,
  `@radix-ui/react-compose-refs` 1.0.0, `@radix-ui/react-compose-refs` 1.0.0,
  `@radix-ui/react-compose-refs` 1.0.0, `@radix-ui/react-compose-refs` 1.1.1,
  `@radix-ui/react-context` 1.0.0, `@radix-ui/react-context` 1.1.1,
  `@radix-ui/react-direction` 1.0.0, `@radix-ui/react-dismissable-layer` 1.1.5,
  `@radix-ui/react-focus-guards` 1.1.1, `@radix-ui/react-focus-scope` 1.1.2,
  `@radix-ui/react-id` 1.0.0, `@radix-ui/react-id` 1.1.0, `@radix-ui/react-popover` 1.1.6,
  `@radix-ui/react-popper` 1.2.2, `@radix-ui/react-portal` 1.1.4, `@radix-ui/react-presence` 1.0.0,
  `@radix-ui/react-presence` 1.1.2, `@radix-ui/react-primitive` 1.0.1,
  `@radix-ui/react-primitive` 2.0.2, `@radix-ui/react-roving-focus` 1.0.2,
  `@radix-ui/react-slot` 1.0.1, `@radix-ui/react-slot` 1.0.1, `@radix-ui/react-slot` 1.1.2,
  `@radix-ui/react-tabs` 1.0.2, `@radix-ui/react-use-callback-ref` 1.0.0,
  `@radix-ui/react-use-callback-ref` 1.0.0, `@radix-ui/react-use-callback-ref` 1.1.0,
  `@radix-ui/react-use-controllable-state` 1.0.0, `@radix-ui/react-use-controllable-state` 1.1.0,
  `@radix-ui/react-use-escape-keydown` 1.1.0, `@radix-ui/react-use-layout-effect` 1.0.0,
  `@radix-ui/react-use-layout-effect` 1.0.0, `@radix-ui/react-use-layout-effect` 1.1.0,
  `@radix-ui/react-use-size` 1.1.0, `aria-hidden` 1.2.6, `canvas-roundrect-polyfill` 0.0.1,
  `clsx` 1.1.1, `cose-base` 1.0.3, `cytoscape` 3.35.1, `cytoscape-cose-bilkent` 4.1.0,
  `dagre-d3-es` 7.0.10, `dayjs` 1.11.23, `decode-named-character-reference` 1.3.0,
  `detect-node-es` 1.1.0, `es6-promise-pool` 2.5.0, `fuzzy` 0.1.3, `get-nonce` 1.0.1,
  `hachure-fill` 0.5.2, `image-blob-reduce` 3.0.1, `jotai` 2.11.0, `jotai-scope` 0.7.2,
  `katex` 0.16.47, `khroma` 2.1.0, `layout-base` 1.0.2, `lodash-es` 4.18.1, `lodash.debounce` 4.0.8,
  `lodash.throttle` 4.1.1, `mdast-util-from-markdown` 1.3.1, `mdast-util-to-string` 3.2.0,
  `mermaid` 10.9.3, `micromark` 3.2.0, `micromark-core-commonmark` 1.1.0,
  `micromark-factory-destination` 1.1.0, `micromark-factory-label` 1.1.0,
  `micromark-factory-space` 1.1.0, `micromark-factory-title` 1.1.0,
  `micromark-factory-whitespace` 1.1.0, `micromark-util-character` 1.2.0,
  `micromark-util-chunked` 1.1.0, `micromark-util-classify-character` 1.1.0,
  `micromark-util-combine-extensions` 1.1.0,
  `micromark-util-decode-numeric-character-reference` 1.1.0, `micromark-util-decode-string` 1.1.0,
  `micromark-util-html-tag-name` 1.2.0, `micromark-util-normalize-identifier` 1.1.0,
  `micromark-util-resolve-all` 1.1.0, `micromark-util-subtokenize` 1.1.0, `nanoid` 4.0.2,
  `nanoid` 3.3.3, `open-color` 1.9.1, `path-data-parser` 0.1.0, `perfect-freehand` 1.2.0,
  `pica` 7.1.1, `png-chunk-text` 1.0.0, `png-chunks-encode` 1.0.0, `png-chunks-extract` 1.0.0,
  `points-on-curve` 1.0.1, `points-on-curve` 0.2.0, `points-on-curve` 0.2.0, `points-on-path` 0.2.1,
  `react` 19.3.1, `react-dom` 19.3.1, `react-remove-scroll` 2.7.2, `react-remove-scroll-bar` 2.3.9,
  `react-style-singleton` 2.2.3, `roughjs` 4.6.4, `scheduler` 0.28.0, `sliced` 1.0.1,
  `stylis` 4.4.0, `ts-dedent` 2.3.0, `tunnel-rat` 0.1.2, `unist-util-stringify-position` 3.0.3,
  `use-callback-ref` 1.3.3, `use-sidecar` 1.1.3, `use-sync-external-store` 1.7.0, `uuid` 9.0.1,
  `zustand` 4.5.7.
- **ISC** — `d3` 7.9.2, `d3-array` 3.2.5, `d3-axis` 3.0.1, `d3-brush` 3.0.1, `d3-chord` 3.0.2,
  `d3-color` 3.1.1, `d3-contour` 4.0.3, `d3-delaunay` 6.0.6, `d3-dispatch` 3.0.2, `d3-drag` 3.0.1,
  `d3-dsv` 3.0.2, `d3-fetch` 3.0.2, `d3-force` 3.0.1, `d3-format` 3.1.3, `d3-geo` 3.1.2,
  `d3-hierarchy` 3.1.3, `d3-interpolate` 3.0.2, `d3-path` 3.1.1, `d3-polygon` 3.0.2,
  `d3-quadtree` 3.0.2, `d3-random` 3.0.2, `d3-scale` 4.0.3, `d3-scale-chromatic` 3.1.1,
  `d3-selection` 3.0.1, `d3-shape` 3.2.1, `d3-time` 3.1.1, `d3-time-format` 4.1.1, `d3-timer` 3.0.2,
  `d3-transition` 3.0.2, `d3-zoom` 3.0.1, `internmap` 1.0.1.
- **BSD-3-Clause** — `d3-array` 2.12.1, `d3-ease` 3.0.2, `d3-path` 1.0.9, `d3-sankey` 0.12.3,
  `d3-shape` 1.3.7.
- **Apache-2.0** — `browser-fs-access` 0.29.1, `crc-32` 0.3.0.
- **(MIT AND Zlib)** — `pako` 2.0.3.
- **(MPL-2.0 OR Apache-2.0)** — `dompurify` 3.1.6.
- **0BSD** — `tslib` 2.9.1.
- **CC0-1.0** — `fractional-indexing` 3.2.0.
- **EPL-2.0** — `elkjs` 0.9.3.

Notes on the non-permissive entries:

- `elkjs` (EPL-2.0) is distributed unmodified in minified form; its source is at
  https://github.com/kieler/elkjs.
- `dompurify` is dual-licensed; it is used here under Apache-2.0.

### Fonts

Excalidraw loads these from `vendor/excalidraw/fonts/`. All are shipped unmodified, as published
in `@excalidraw/excalidraw` 0.18.0.

| Font | Licence | Copyright / source |
|---|---|---|
| Virgil | SIL OFL 1.1 | Your Own Font Foundry; Ellinor Rapp — https://github.com/excalidraw/virgil |
| Excalifont | SIL OFL 1.1 | Excalidraw; Ján Filípek / DizajnDesign — https://github.com/excalidraw/excalidraw |
| Cascadia Code 2005.150 | SIL OFL 1.1 | Microsoft Corporation — https://github.com/microsoft/cascadia-code |
| Comic Shanns 1.3.0 | MIT | Shannon Miwa and contributors — https://github.com/shannpersand/comic-shanns |
| Assistant | SIL OFL 1.1 | The Assistant Project Authors; The Source Sans Pro Authors — https://github.com/hafontia/Assistant |
| Liberation Sans 1.05 | GPL-2.0 with the Liberation font exception | Red Hat, Inc.; Ascender Corporation. The file shipped here, `vendor/excalidraw/fonts/Liberation/LiberationSans-Regular.woff2`, is byte-identical to the Liberation Sans asset of the `@excalidraw/excalidraw` 0.18.0 npm package. FreeType reports 675 glyphs in it, while the Regular SFD in the one archive compared, `liberation-fonts-1.05.tar.gz` at liberationfonts/liberation-1.7-fonts commit 29a6b7d3e06d, has 671 `StartChar` entries. Corresponding source for this 675-glyph WOFF2 has not been identified. Project history: https://github.com/liberationfonts/liberation-fonts. Release history: https://github.com/liberationfonts/liberation-1.7-fonts/blob/29a6b7d3e06db1539af34f5cee9a2d688c98e641/releases/liberation-fonts-1.05.tar.gz. GPLv2 text in UPSTREAM-LICENSES.txt |
| Lilita One | SIL OFL 1.1 | Juan Montoreano |
| Nunito | SIL OFL 1.1 | The Nunito Project Authors — https://github.com/googlefonts/nunito |
| Xiaolai SC | SIL OFL 1.1 | LXGW; Nozomi Seto — https://github.com/lxgw/kose-font |

## Security claim

The short-code-length-as-security-parameter argument cites Georgiev & Shmatikov,
"Gone in Six Characters", arXiv:1604.02734 — academic and freely citable.

## Judge design

Built on the public LLM-as-a-judge literature; citations inline in
`rubric/judge-rules.md`.
