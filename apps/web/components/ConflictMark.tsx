// The mark on a bill or a client with a client conflict (K-62; design spec section 11): the word
// "Conflict", never only a color, linking to the workspace's conflicts page.
import Link from "next/link";
import { plural } from "@/lib/format";

export function ConflictMark({ slug, count }: { slug: string; count: number }) {
  if (count === 0) return null;
  return (
    <Link className="conflict-mark" href={`/w/${slug}/conflicts`} title={`${plural(count, "client conflict")}: see the conflicts page`}>
      Conflict
    </Link>
  );
}
