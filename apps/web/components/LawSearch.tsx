import Form from "next/form";
import Link from "next/link";
import { withPublic } from "@/lib/data/public";
import { statuteItems } from "@/lib/data/statuteSearch";
import { SearchHint } from "@/components/SearchHint";
import { MAX_QUERY, MIN_QUERY, normalizeQuery } from "@/lib/search";

export async function LawSearch({ state, q: raw }: { state?: string; q?: string | string[] }) {
  const q = normalizeQuery(Array.isArray(raw) ? raw[0] : raw);
  const action = state ? `/law/${state}` : "/law";
  const hint = state ? "Citation or heading" : "Citation, heading or code name";
  const results = q.length >= MIN_QUERY
    ? await withPublic(client => statuteItems(client, q, state, 21))
    : [];
  return (
    <section className="section" aria-label="Search statutes">
      <Form action={action} scroll={false} role="search" className="row bill-search law-search">
        <label htmlFor="law-q" className="sr-only">{state ? "Search this code" : "Search statutes and codes"}</label>
        <input key={q} type="search" name="q" id="law-q" defaultValue={q} maxLength={MAX_QUERY}
          placeholder={hint} className="grow" />
        <button className="btn" type="submit">Search</button>
        {q ? <Link href={action} scroll={false}>Clear</Link> : null}
        <SearchHint>{hint}</SearchHint>
      </Form>
      {q && !results.length ? <p className="note">{q.length < MIN_QUERY
        ? "Enter at least two characters." : "No matches. Try a citation or another heading."}</p> : null}
      {results.length > 0 ? (
        <>
          <ul className="plain-list law-search-results">
            {results.slice(0, 20).map(item => (
              <li key={item.id}>
                <Link href={item.href}>
                  {item.number ? <span className="bill-no">{item.number}</span> : null}
                  {item.number ? " " : ""}
                  {item.title}
                </Link>
                {" "}<span className="note">{item.context}</span>
              </li>
            ))}
          </ul>
          {results.length > 20 ? <p className="note">First 20 matches. Narrow your search to see more.</p> : null}
        </>
      ) : null}
    </section>
  );
}
