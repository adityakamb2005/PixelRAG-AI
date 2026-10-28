import fs from "node:fs/promises";
import { createHash } from "node:crypto";
import YAML from "yaml";
import openapiTS, { astToString } from "openapi-typescript";
const source = await fs.readFile(
  new URL("../../../contracts/openapi.yaml", import.meta.url),
  "utf8",
);
const spec = YAML.parse(source);
spec.paths = Object.fromEntries(
  Object.entries(spec.paths).filter(([path]) => !path.startsWith("/internal/")),
);
delete spec.components.securitySchemes.ServiceBearer;
// Keep only components reachable from public paths/security; no private AI types ship.
const used = new Set();
function visit(value) {
  if (!value || typeof value !== "object") return;
  if (value.$ref?.startsWith("#/components/") && !used.has(value.$ref)) {
    used.add(value.$ref);
    visit(
      value.$ref
        .split("/")
        .slice(1)
        .reduce((item, key) => item?.[key], spec),
    );
  }
  Object.values(value).forEach(visit);
}
visit(spec.paths);
for (const [section, entries] of Object.entries(spec.components)) {
  if (section === "securitySchemes") continue;
  spec.components[section] = Object.fromEntries(
    Object.entries(entries).filter(([name]) =>
      used.has(`#/components/${section}/${name}`),
    ),
  );
}
const generated = astToString(await openapiTS(spec));
const target = new URL("../lib/api/generated.ts", import.meta.url);
await fs.mkdir(new URL("../lib/api/", import.meta.url), { recursive: true });
await fs.writeFile(
  target,
  `// Generated from contracts/openapi.yaml; SHA256 ${createHash("sha256").update(source).digest("hex")}\n${generated}`,
);
