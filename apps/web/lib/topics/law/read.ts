// A topic's stored law for its page (K-1082), public and workspace alike: one read by key, on the
// connection the counts then use, so the page opens no more connections than before. Read fresh, not
// from the shared cache: the reader who just had it compared must see it. A failed read leaves the
// section out and never takes the page down.
import { publicConnection, type PublicConnection } from "@/lib/cache";
import { heldCodes, storedLaw } from "@/lib/workspace-slots/server";
import type { TopicAddress } from "@/lib/topics/address";
import { policyTopic } from "@/lib/topics/policies";
import type { StoredLaw } from "./compare";
import { lawKey } from "./key";

export type LawRead = { law: StoredLaw | null; held: string[]; canCompare: boolean; on: PublicConnection };

export async function readTopicLaw(addr: TopicAddress): Promise<LawRead | null> {
  if (!addr.q || addr.topic.parts.length === 0 || policyTopic(addr.topic.parts)) return null;
  const key = lawKey(addr.topic.parts);
  if (!key) return null;
  const on = publicConnection();
  try {
    const { law, held } = await on.use(async (c) => {
      const law = await storedLaw(c, key);
      return { law, held: law?.held ?? (await heldCodes(c)) };
    });
    return { law, held, canCompare: held.length > 0, on };
  } catch (error) {
    console.error("topic page: the stored law was not read", error);
    return { law: null, held: [], canCompare: false, on };
  }
}
