// What an answer is written from (K-700): a version's bill, label, and stored text hash, read in one
// indexed lookup so a cache hit needs no text; and on a miss, the text itself (readSources), every
// version a run needs in one query, cut at a line break near the cap (K-1028, decision 0899).
import type { ClientBase } from "pg";

export type VersionSource = {
  versionId: string;
  billId: string;
  versionLabel: string;
  /** "WA HB 1000 (2025-26)" */
  billLabel: string;
  /** The stored text's SHA-256 (core.bill_versions.text_sha256), hex; null when there is no text yet. */
  textSha256: string | null;
};

export async function versionSource(client: ClientBase, versionId: string): Promise<VersionSource | null> {
  const { rows } = await client.query<VersionSource>(
    `select v.id as "versionId", v.bill_id as "billId", v.version_label as "versionLabel",
            upper(j.abbr) || ' ' || b.identifier || ' (' || s.name || ')' as "billLabel",
            case when v.text_object_key is not null then encode(v.text_sha256, 'hex') end as "textSha256"
       from core.bill_versions v
       join core.bills b on b.id = v.bill_id and b.removed_at is null
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
      where v.id = $1 and v.removed_at is null`,
    [versionId],
  );
  return rows[0] ?? null;
}

export type SourceText = {
  text: string;
  /** Characters read: the text's length. */
  inputChars: number;
  /** The version's stored characters (the sum of its sections). */
  textChars: number;
  /** True when the text was longer than the cap, so only its opening was read. */
  truncated: boolean;
};

export type VersionRef = { billId: string; versionId: string };

type Row = { versionId: string; heading: string | null; body: string; fullLength: number; sections: number; chars: string };

/**
 * Each version's sections as plain text, at most `cap` characters each, in one query for all of
 * them (decision 0899): an answer reads its text once per run, never once per part. The database
 * sends no section that starts past the cap and no more of a section than the cap, so a very long
 * version costs no more than the cap to read. The text is the stored text as it is, not the
 * reading page's cleaned copy: a model reads a printer's line-end hyphen as well as a person does,
 * and cleaning would cost a second query and a second copy of the text. Null for a version with no
 * sections (or not of its bill).
 */
export async function readSources(client: ClientBase, refs: readonly VersionRef[], cap: number): Promise<(SourceText | null)[]> {
  if (refs.length === 0) return [];
  const { rows } = await client.query<Row>(
    `with totals as (
       select a.version_id, count(*)::int as n, coalesce(sum(a.char_end - a.char_start), 0)::bigint as chars
         from core.bill_version_sections a
        where a.version_id = any($1::uuid[])
        group by a.version_id)
     select s.version_id as "versionId", s.heading, left(s.body, $3) as body, length(s.body) as "fullLength", t.n as sections, t.chars
       from unnest($1::uuid[], $2::uuid[]) as r(version_id, bill_id)
       join core.bill_versions v on v.id = r.version_id and v.bill_id = r.bill_id
       join totals t on t.version_id = v.id
       join core.bill_version_sections s on s.version_id = v.id and s.char_start < $3
      order by s.version_id, s.ordinal`,
    [refs.map((r) => r.versionId), refs.map((r) => r.billId), cap],
  );
  const by = new Map<string, Row[]>();
  for (const r of rows) {
    const list = by.get(r.versionId);
    if (list) list.push(r);
    else by.set(r.versionId, [r]);
  }
  return refs.map((ref) => {
    const list = by.get(ref.versionId);
    return list ? assemble(list, cap) : null;
  });
}

/** One version's rows as text, cut at a line break before `cap` when it is longer. */
function assemble(rows: readonly Row[], cap: number): SourceText {
  const pieces: string[] = [];
  let length = 0;
  let cut = rows.length < rows[0]!.sections;
  for (const r of rows) {
    // The database sends at most `cap` characters of a section; a longer one is cut however it fits.
    if (r.body.length < r.fullLength) cut = true;
    const sep = pieces.length ? 2 : 0;
    const piece = r.heading ? `${r.heading}\n${r.body}` : r.body;
    const room = cap - length - sep;
    if (piece.length <= room) {
      pieces.push(piece);
      length += sep + piece.length;
      continue;
    }
    cut = true;
    const at = piece.lastIndexOf("\n", room);
    // With no line break in reach, a first section is cut at the cap so something is read.
    const end = at > 0 ? at : pieces.length === 0 ? room : 0;
    if (end > 0) {
      pieces.push(piece.slice(0, end));
      length += sep + end;
    }
    break;
  }
  const text = pieces.join("\n\n");
  return { text, inputChars: text.length, textChars: Math.max(Number(rows[0]!.chars), text.length), truncated: cut };
}

/**
 * The stored characters of each version, from the sections' offsets (no text is read): what the
 * panel needs to say about how many tokens a run reads (decision 0899).
 */
export async function textSizes(client: ClientBase, versionIds: readonly string[]): Promise<Record<string, number>> {
  if (versionIds.length === 0) return {};
  const { rows } = await client.query<{ id: string; chars: string }>(
    `select a.version_id as id, sum(a.char_end - a.char_start)::bigint as chars
       from core.bill_version_sections a
      where a.version_id = any($1::uuid[])
      group by a.version_id`,
    [[...versionIds]],
  );
  return Object.fromEntries(rows.map((r) => [r.id, Number(r.chars)]));
}
