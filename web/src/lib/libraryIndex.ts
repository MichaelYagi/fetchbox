// Every title in the library, page by page (there can be more than one page of them), by
// id: what a card about an added title says (In library, Missing, Downloading, Not monitored;
// see statusOf in PosterCard). Asked once per page that needs it.
import { get, type S, type Title } from "./api.ts";

export async function loadTitles(): Promise<Map<string, Title>> {
  const all = new Map<string, Title>();
  let cursor: string | null = null;
  for (let n = 0; n < 200; n++) {
    const page: S["TitlePage"] = await get<S["TitlePage"]>("/titles", {
      limit: 500,
      ...(cursor ? { cursor } : {}),
    });
    for (const t of page.items) all.set(t.id, t as Title);
    cursor = page.next_cursor;
    if (!cursor) break;
  }
  return all;
}
