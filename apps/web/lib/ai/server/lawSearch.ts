import type { ClientBase } from "pg";
import { BROAD, bareWords, headingQuery, leadWords, spellings, type AskedSection, type LawName, type WordCount } from "@/lib/topics/law/find";
import type { LawPlan } from "@/lib/topics/law/plan";

// The search of the law's text (K-1185 to K-1187). Each question has two lists: names of its subject
// and words of a rule on it. A section must hold one of each. The index is asked for the words
// alone, never for phrases: it keeps no positions, so a phrase makes the database read every text that
// holds its words, in every state, which took over a minute for a broad one. Order and closeness are
// judged after, on the few texts of one state that are left.

/** How much of a section's text is indexed (statutes_state_words); the query must say the same. */
const INDEXED = "to_tsvector('english', left(s.body, 200000))";
/** Sections longer than this, in bytes, are few and searched whole (statutes_long_bodies; the query must say the same). */
const LONG = "octet_length(s.body) > 90000";
/** Of those, the ones the word index does not hold whole. The rest are found by it like any other text, and reading them all took New York's search past its time (K-1205). */
const PAST_INDEX = `${LONG} and octet_length(s.body) > 200000`;
/** A text is searched in parts, each a little over the last so no phrase falls between two. A phrase's place is only sure in a text's first 16,383 words. */
export const PART = 50_000;
const OVERLAP = 1_000;
/** Texts read through for each question of one state: those that hold the most of its rule words. */
type Reads = { each: number; topic: number; long: boolean };
/**
 * And of those that also hold one of the topic's own names, the shortest (K-1195, K-1196): a short law
 * made for one subject holds few of the rule's words, and counting them puts every long law before it.
 */
const FULL: Reads = { each: 100, topic: 60, long: true };
/** What is read when the first try runs out of time: fewer texts, and none only for its length. A state read less is better than one not read (K-1205). */
const FEWER: Reads = { each: 40, topic: 30, long: false };
/** Then the texts the index does not hold whole, by themselves. */
const LONG_ONLY: Reads = { each: 0, topic: 0, long: true };
const SEARCH_MS = 20_000;

/** The words as rows, and for each question its subject and rule words as queries: `n` words in any place, `e` as phrases. */
const WORDS = `p as materialized (
       select q, side, t, plainto_tsquery('english', t) as n, phraseto_tsquery('english', t) as e
         from unnest($1::int[], $2::text[], $3::text[]) as x(q, side, t) where numnode(plainto_tsquery('english', t)) > 0),
     g as materialized (
       select q, (string_agg('(' || n::text || ')', ' | ') filter (where side = 'about'))::tsquery as an,
              (string_agg('(' || e::text || ')', ' | ') filter (where side = 'about'))::tsquery as ae,
              (string_agg('(' || n::text || ')', ' | ') filter (where side = 'says'))::tsquery as sn
         from p group by q)`;

function wordRows(plan: LawPlan): [number[], string[], string[]] {
  const every = (words: readonly string[] = []) => [...new Set(words.flatMap((t) => [t, ...spellings(t)]))];
  const rows = plan.policies.flatMap((p, q) => [...every(p.about).map((t) => [q, "about", t] as const), ...every(p.says).map((t) => [q, "says", t] as const)]);
  return [rows.map((r) => r[0]), rows.map((r) => r[1]), rows.map((r) => r[2])];
}

/**
 * How much law each question's words find, and each word beside the other list's: the states, and the
 * sections up to one over BROAD. Asked before any state is read, so words no code uses are replaced.
 */
export async function countWords(c: ClientBase, plan: LawPlan): Promise<WordCount[]> {
  const words = wordRows(plan);
  if (words[0].length === 0) return [];
  // Counted beside the rule's words as a name is, but kept out of what the names find together.
  for (const [q, p] of plan.policies.entries()) for (const w of bareWords(p.about)) { words[0].push(q); words[1].push("bare"); words[2].push(w); }
  await c.query("set local statement_timeout = '25s'");
  const { rows } = await c.query<WordCount>(
    `with ${WORDS},
     w as materialized (
       select q, null::text as side, null::text as text, an && sn as n from g
       union all
       select p.q, p.side, p.t, case when p.side = 'says' then g.an && p.n else p.n && g.sn end from p join g using (q))
     select w.q, w.side, w.text, r.places, r.n, case when w.side is null then r.ids end as "where" from w cross join lateral (
       select count(distinct x.jurisdiction_id)::int as places, (case when count(*) > ${BROAD} then count(*) else count(distinct (x.jurisdiction_id, x.cite)) end)::int as n, array_agg(distinct x.jurisdiction_id) as ids from (
         select s.jurisdiction_id, s.cite from core.statutes s
          where ${INDEXED} @@ w.n and s.jurisdiction_id <> 'ocd-jurisdiction/country:us/government' limit ${BROAD + 1}) x) r`,
    words,
  );
  return rows;
}

/**
 * What state codes call the subjects of a plan (K-1187): the two-word names their headings print that
 * begin as the plan's own do. A model asked for "solar energy device" does not think of "solar
 * collector", which is all that several states' laws say.
 */
export async function namesInLaw(c: ClientBase, plan: LawPlan): Promise<LawName[]> {
  const words = leadWords(plan);
  if (words.length === 0) return [];
  await c.query("set local statement_timeout = '15s'");
  const { rows } = await c.query<LawName>(
    `with found as (
       select w, h.jurisdiction_id, lower(m[1]) as name, regexp_replace(lower(m[1]), '([[:alpha:]]{3})s$', '\\1') as one
         from unnest($1::text[]) as w
         cross join lateral (
           select n.jurisdiction_id, n.heading from core.statute_nodes n
            where n.removed_at is null and to_tsvector('simple', n.heading) @@ to_tsquery('simple', w)
              and n.jurisdiction_id <> 'ocd-jurisdiction/country:us/government' limit 3000) h
         cross join lateral regexp_matches(h.heading, '\\m(' || w || '[ -][[:alpha:]]{3,})', 'gi') m),
     named as (
       select w, min(name) as name, count(distinct jurisdiction_id)::int as places,
              row_number() over (partition by w order by count(distinct jurisdiction_id) desc, one) as n
         from found where one !~ '[ -](and|are|for|from|may|not|other|shall|such|that|the|under|used|when|which|with)$'
        group by w, one)
     select name, places from named where n <= 12 order by w, n`,
    [words],
  );
  return rows;
}

/**
 * Each question's own search of one state's law. The index alone says how many of the rule's words
 * each section holds beside a name of the subject, so only the likeliest are read (K-1187). A
 * section's place is how many of those words stand near a name and how near, for its length, then
 * whether its heading holds them. A name's words apart from each other count half: New Mexico writes
 * "guaranteed utility savings contract" where a plan says "guaranteed energy savings". Only the newest
 * text of a section still in the code counts. Those that name the topic itself are told apart, and
 * read first (K-1195). The index holds the start of each text, so a state's few very long ones are
 * always read through, in parts (K-1186).
 */
export const sectionsByQuestion = async (c: ClientBase, jurisdictionId: string, plan: LawPlan): Promise<AskedSection[]> => (await searchLaw(c, jurisdictionId, plan)).asked;

/** The same, and whether part of the law could not be searched in time: then a question it found nothing for is not known to have nothing (K-1205). */
export async function searchLaw(c: ClientBase, jurisdictionId: string, plan: LawPlan): Promise<{ asked: AskedSection[]; partial: boolean }> {
  const words = wordRows(plan);
  if (words[0].length === 0) return { asked: [], partial: false };
  await c.query(`set local statement_timeout = ${SEARCH_MS}`);
  /** The rows, or null when the search ran out of time; the transaction goes on either way. */
  const search = async (reads: Reads): Promise<AskedSection[] | null> => {
    await c.query("savepoint law_search");
    try {
      return (await c.query<AskedSection>(searchFor(reads), [...words, jurisdictionId, headingQuery(plan.policies.flatMap((p) => p.about ?? [])), plan.terms])).rows;
    } catch (error) {
      if ((error as { code?: string }).code !== "57014") throw error;
      await c.query("rollback to savepoint law_search");
      return null;
    }
  };
  const all = await search(FULL);
  if (all) return { asked: all, partial: false };
  const some = await search(FEWER);
  if (!some) throw Object.assign(new Error("the search of a state's law ran out of time"), { code: "57014" });
  const long = await search(LONG_ONLY);
  // The two take turns: neither search knows how the other's finds would have ranked beside its own.
  const asked = plan.policies.flatMap((_, q) => {
    const [a, b] = [some, long ?? []].map((rows) => rows.filter((s) => s.q === q)) as [AskedSection[], AskedSection[]];
    const mixed = Array.from({ length: Math.max(a.length, b.length) }, (_, i) => [a[i], b[i]]).flat().filter((s) => s !== undefined);
    return mixed.filter((s, i) => mixed.findIndex((x) => x.cite === s.cite) === i);
  });
  return { asked, partial: true };
}

const searchFor = (reads: Reads): string =>
    `with ${WORDS},
     topic as materialized (
       select (string_agg('(' || plainto_tsquery('english', t)::text || ')', ' | '))::tsquery as n,
              (string_agg('(' || phraseto_tsquery('english', t)::text || ')', ' | '))::tsquery as e
         from unnest($6::text[]) as t where numnode(plainto_tsquery('english', t)) > 0),
     held as materialized (
       select p.q, h.cite, count(*) as words
         from p join g using (q)
         cross join lateral (select distinct s.cite from core.statutes s where s.jurisdiction_id = $4 and ${INDEXED} @@ (g.an && p.n)) h
        where p.side = 'says' group by p.q, h.cite),
     cites as materialized (
       select cite from (select cite, row_number() over (partition by q order by words desc, cite) as n from held) b where n <= ${reads.each}
       union
       select cite from (
         select h.cite, row_number() over (partition by g.q order by h.size, h.cite) as n
           from g cross join topic
           cross join lateral (select s.cite, max(octet_length(s.body)) as size from core.statutes s where s.jurisdiction_id = $4 and ${INDEXED} @@ (topic.n && g.an && g.sn) group by s.cite) h) b
        where n <= ${reads.topic}
       ${reads.long ? `union
       select s.cite from core.statutes s where s.jurisdiction_id = $4 and ${PAST_INDEX}` : ""}
       union
       (select cite from core.statute_nodes
         where jurisdiction_id = $4 and removed_at is null and level = 'section' and to_tsvector('simple', heading) @@ to_tsquery('simple', $5) limit 50)),
     -- A lateral with a limit: a plain join may read every heading of the state to match a few hundred.
     live as materialized (
       select n.cite, n.heading, n.sort_key, h.head, h.head || to_tsvector('english', substr(s.body, i * ${PART} + 1, ${PART + OVERLAP})) as body
         from cites
         cross join lateral (select x.cite, x.heading, x.sort_key from core.statute_nodes x where x.jurisdiction_id = $4 and x.cite = cites.cite and x.removed_at is null limit 1) n
         cross join lateral (select to_tsvector('english', coalesce(n.heading, '')) as head) h
         cross join lateral (select body from core.statutes x where x.jurisdiction_id = $4 and x.cite = cites.cite order by x.as_of desc limit 1) s
         cross join lateral generate_series(0, greatest(length(s.body) - 1, 0) / ${PART}) as i),
     near as (
       select g.q, l.cite, l.heading, l.sort_key, p.t,
              greatest(least(1, 40 * max(case when l.body @@ (g.ae && p.e) then ts_rank_cd(l.body, g.ae && p.e, 1) else 0 end)),
                       least(0.5, 20 * max(ts_rank_cd(l.body, g.an && p.n, 1)))) as near,
              bool_or(l.body @@ g.ae)::int as named, bool_or(l.head @@ g.an)::int as head_about, bool_or(l.head @@ g.sn)::int as head_says,
              coalesce(bool_or(l.body @@ topic.e), false) as topic
         from live l cross join g cross join topic join p on p.q = g.q and p.side = 'says'
        where l.body @@ (g.an && p.n)
        group by g.q, l.cite, l.heading, l.sort_key, p.t),
     scored as (
       select q, cite, heading, sort_key, sum(near) + 0.2 * max(named) + max(head_about) + 0.5 * max(head_says) as score, bool_or(topic) as topic
         from near group by q, cite, heading, sort_key),
     ranked as (select *, row_number() over (partition by q order by score desc, sort_key) as n,
              row_number() over (partition by q, topic order by score desc, sort_key) as nth from scored where score > 0)
     select q, cite, heading, topic from ranked where n <= 12 or (topic and nth <= 12) order by q, n`;
