// Serve just this example and its runtime. Never expose the repository root
// (which can contain .env files and other local configuration).
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { pathToFileURL } from "node:url";

const routes = new Map([
  ["/examples/wasm/", ["index.html", "text/html"]],
  ["/examples/wasm/booth.css", ["booth.css", "text/css"]],
  ["/examples/wasm/browser.mjs", ["browser.mjs", "text/javascript"]],
  ["/examples/wasm/booth.mjs", ["booth.mjs", "text/javascript"]],
  ["/sdk/providers.js", ["../../sdk/providers.js", "text/javascript"]],
  ["/sdk/index.js", ["../../sdk/index.js", "text/javascript"]],
  ["/sdk/pipeline.js", ["../../sdk/pipeline.js", "text/javascript"]],
  ["/wasm/bloodstream.wasm", ["../../wasm/bloodstream.wasm", "application/wasm"]]
]);

export function serve(port = 8080) {
  const server = createServer(async (req, res) => {
    const path = req.url.split("?")[0];
    if (path === "/") return res.writeHead(302, { Location: "/examples/wasm/" }).end();
    const route = routes.get(path);
    if (!route) return res.writeHead(404).end();
    const [file, type] = route;
    try {
      const data = await readFile(new URL(file, import.meta.url));
      res.writeHead(200, { "Content-Type": type, "Cache-Control": "no-store" }).end(data);
    } catch {
      res.writeHead(404).end("Missing asset. Did you run sh wasm/build.sh?");
    }
  });
  return server.listen(port, "127.0.0.1");
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const server = serve();
  server.on("listening", () => console.log("Open http://127.0.0.1:8080/examples/wasm/"));
}
