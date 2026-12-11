import { writeFile } from "node:fs/promises";
import { homeOg } from "../blog/og.ts";

await writeFile(
  new URL("../public/social-preview.png", import.meta.url),
  await homeOg(),
);
