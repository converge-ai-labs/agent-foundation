import { docsLlmsIndex } from "@/lib/source";

export const revalidate = false;

export async function GET() {
  return new Response(await docsLlmsIndex(), {
    headers: { "Content-Type": "text/markdown; charset=utf-8" },
  });
}
