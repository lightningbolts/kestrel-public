import type { ClientBase } from "pg";
import { billTag, sharedRead, type PublicConnection } from "@/lib/cache";
import { TEXT_LIMIT } from "@/lib/data/versions";
import { perRequest } from "@/lib/requestCache";

/**
 * The section numbers and headings of one version, for the page's #sec-<n> anchors (K-919). Only the
 * sections the text page prints, so every link lands on its section there. Headings alone: the
 * text itself stays on the text page. `versionId` is one of the bill's own versions, already read.
 */
export const loadSections = perRequest((billId: string, versionId: string, on?: PublicConnection) =>
  sharedRead(["bill-section-heads", billId, versionId], (client) => readSections(client, versionId), {
    tags: [billTag(billId)],
    on,
  }),
);

export async function readSections(client: ClientBase, versionId: string) {
  const { rows } = await client.query<{ ordinal: number; heading: string }>(
    `select s.ordinal, s.heading from core.bill_version_sections s
      where s.version_id = $1 and s.char_start < $2
      order by s.ordinal`,
    [versionId, TEXT_LIMIT],
  );
  return rows;
}
