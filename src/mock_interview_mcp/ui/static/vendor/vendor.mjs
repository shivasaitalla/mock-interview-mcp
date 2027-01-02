// Regenerates the vendored board. Not run by the app: the output is committed, and the page loads it
// through an import map with no build step.
//
//   tmp=$(mktemp -d)
//   cp src/mock_interview_mcp/ui/static/vendor/package*.json "$tmp"
//   (cd "$tmp" && npm ci --ignore-scripts --registry https://registry.npmjs.org/)
//   node src/mock_interview_mcp/ui/static/vendor/vendor.mjs "$tmp"
//
// excalidraw/ is @excalidraw/excalidraw's dist/prod, copied byte for byte: its chunks, locales, fonts and
// CSS keep their relative layout. deps/ holds one browser ESM file per bare specifier that build imports
// (plus react-dom/client), made by one esbuild pass with code splitting so React, jotai and every other
// package exist once. The script then rewrites the import map and its CSP hash in ../index.html, and
// writes packages.json and THIRD-PARTY-LICENSES.txt for every package that ended up in deps/.
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const work = path.resolve(process.argv[2] ?? ".");
const here = path.dirname(new URL(import.meta.url).pathname);
const modules = path.join(work, "node_modules");
const esbuild = createRequire(path.join(work, "package.json"))("esbuild");
const pkg = path.join(modules, "@excalidraw/excalidraw");
const dist = path.join(pkg, "dist/prod");
// Resolve every dependency as Excalidraw itself would: some are nested under its own node_modules.
const require = createRequire(path.join(pkg, "package.json"));

// 1. Excalidraw, verbatim.
fs.rmSync(path.join(here, "excalidraw"), { recursive: true, force: true });
fs.cpSync(dist, path.join(here, "excalidraw"), { recursive: true });

// 2. Every bare specifier the Excalidraw build imports, found by esbuild rather than by regex.
const bare = new Set(["react-dom/client"]);
await esbuild.build({
  entryPoints: fs.readdirSync(dist, { recursive: true }).filter((f) => f.endsWith(".js")).map((f) => path.join(dist, f)),
  bundle: true,
  write: false,
  outdir: "/unused",
  format: "esm",
  logLevel: "silent",
  plugins: [{
    name: "collect",
    setup(b) {
      b.onResolve({ filter: /^[^./]/ }, (a) => (bare.add(a.path), { path: a.path, external: true }));
    },
  }],
});

// 3. One re-export stub per specifier, judged by what esbuild resolves for the browser. An ES module is
// re-exported with `export *` (plus its default, if any); esbuild cannot do that for CommonJS, so a
// CommonJS module's names are read by loading it in a throwaway node process.
const stubs = path.join(pkg, "vendor-stubs");
fs.rmSync(stubs, { recursive: true, force: true });
fs.mkdirSync(stubs);
const file = (spec) => spec.replace(/^@/, "").replaceAll("/", "__");
const ident = /^[A-Za-z_$][\w$]*$/;
const probe = async (spec, code) => {
  const stub = path.join(stubs, "probe.js");
  fs.writeFileSync(stub, code);
  try {
    const { metafile } = await esbuild.build({
      entryPoints: [stub], bundle: true, write: false, outdir: "/unused", format: "esm",
      platform: "browser", metafile: true, logLevel: "silent", absWorkingDir: work,
    });
    const target = metafile.inputs[path.relative(work, stub)].imports[0].path;
    return { format: metafile.inputs[target].format, exports: Object.values(metafile.outputs)[0].exports };
  } catch {
    return null;
  }
};
const entryPoints = {};
for (const spec of [...bare].sort()) {
  const from = JSON.stringify(spec);
  const star = await probe(spec, `export * from ${from};`);
  const hasDefault = (await probe(spec, `export { default } from ${from};`)) !== null;
  let body;
  if (star.format === "cjs") {
    const url = pathToFileURL(require.resolve(spec)).href;
    const keys = execFileSync(process.execPath, ["--input-type=module", "-e",
      `console.log(JSON.stringify(Object.keys(await import(${JSON.stringify(url)}))))`]);
    const names = JSON.parse(keys).filter((n) => ident.test(n) && n !== "__esModule");
    body = `export { ${[...new Set([...names, "default"])].join(", ")} } from ${from};\n`;
  } else if (star.exports.length || hasDefault) {
    body = `export * from ${from};\n` + (hasDefault ? `export { default } from ${from};\n` : "");
  } else {
    body = `import ${from};\n`;
  }
  fs.writeFileSync(path.join(stubs, `${file(spec)}.js`), body);
  entryPoints[file(spec)] = path.join(stubs, `${file(spec)}.js`);
}
fs.rmSync(path.join(stubs, "probe.js"));

fs.rmSync(path.join(here, "deps"), { recursive: true, force: true });
const result = await esbuild.build({
  entryPoints,
  absWorkingDir: work,
  bundle: true,
  splitting: true,
  format: "esm",
  platform: "browser",
  target: "es2022",
  minify: true,
  legalComments: "none", // the full texts are in THIRD-PARTY-LICENSES.txt
  define: { "process.env.NODE_ENV": '"production"' },
  outdir: path.join(here, "deps"),
  chunkNames: "chunk-[hash]",
  metafile: true,
  logLevel: "warning",
});

// 4. The import map and its CSP hash.
const imports = { "@excalidraw/excalidraw": "/static/vendor/excalidraw/index.js" };
for (const spec of [...bare].sort()) imports[spec] = `/static/vendor/deps/${file(spec)}.js`;
const map = `\n${JSON.stringify({ imports }, null, 2)}\n`;
const sha = createHash("sha256").update(map).digest("base64");
const html = path.join(here, "..", "index.html");
fs.writeFileSync(
  html,
  fs.readFileSync(html, "utf8")
    .replace(/(<script type="importmap">)[\s\S]*?(<\/script>)/, `$1${map}$2`)
    .replace(/'sha256-[^']*'/, `'sha256-${sha}'`),
);

// 5. Every package in the output, with its licence text.
// Keyed by directory: two versions of one package can both be in the output.
const seen = new Map([[pkg, "@excalidraw/excalidraw"]]);
for (const input of Object.keys(result.metafile.inputs)) {
  const m = input.match(/^(.*node_modules\/((?:@[^/]+\/)?[^/]+))\//);
  if (m) seen.set(path.join(work, m[1]), m[2]);
}
const packages = [];
let licences = "Licence texts for the third-party code under this directory. Fonts: see UPSTREAM-LICENSES.txt.\n";
for (const [dir, name] of [...seen].sort((a, b) => a[1].localeCompare(b[1]) || a[0].localeCompare(b[0]))) {
  const meta = JSON.parse(fs.readFileSync(path.join(dir, "package.json"), "utf8"));
  const texts = fs.readdirSync(dir).filter((f) => /^(licen[cs]e|copying|notice)/i.test(f));
  const text = texts.map((t) => fs.readFileSync(path.join(dir, t), "utf8").trim()).join("\n\n");
  const licence = typeof meta.license === "string" ? meta.license
    : meta.license?.type ?? meta.licenses?.[0]?.type ?? (/^\(?The MIT License|^MIT License/.test(text) ? "MIT" : "SEE LICENSE FILE");
  packages.push({ name, version: meta.version, license: licence });
  licences += `\n${"=".repeat(78)}\n${name}@${meta.version} (${licence})\n${"=".repeat(78)}\n`;
  licences += text ? `${text}\n` : "(no licence file in the published package: see UPSTREAM-LICENSES.txt)\n";
}
fs.writeFileSync(path.join(here, "packages.json"), JSON.stringify(packages, null, 2) + "\n");
fs.writeFileSync(path.join(here, "THIRD-PARTY-LICENSES.txt"), licences);
for (const p of packages) console.log(`${p.name}\t${p.version}\t${p.license}`);
