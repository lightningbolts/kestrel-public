// A person's name as an underlined link to the profile, then the party suffix such as D-15
// (design spec section 4, "Name link"). The suffix is a letter, so party never rests on color.
import Link from "next/link";
import { partyKey, partySuffix } from "@/lib/party";

export function PersonName({
  id,
  name,
  party,
  district,
  prefetch,
}: {
  id: string | null;
  name: string;
  party: string | null;
  district?: string | null;
  /** False in a dense list, where prefetching every row costs more than it saves (K-325). */
  prefetch?: false;
}) {
  const suffix = partySuffix(party, district);
  return (
    <span>
      {id ? (
        <Link className="person-link" href={`/people/${id}`} prefetch={prefetch}>
          {name}
        </Link>
      ) : (
        name
      )}
      {suffix ? <span className={partyKey(party)}> {suffix}</span> : null}
    </span>
  );
}
