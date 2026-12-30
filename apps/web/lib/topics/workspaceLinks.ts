// Workspace links for the topic comparison page (K-951): the alert editor with the topic
// prefilled, and the CSV export with the same address fields.
import { TOPIC_PLACES } from "@/lib/topicAlertKinds";
import { topicQuery, type TopicAddress } from "@/lib/topics/address";

export function topicAlertHref(slug: string, addr: TopicAddress): string {
  const p = new URLSearchParams();
  p.set("topic", addr.active.bills);
  p.set("said", addr.q);
  const places = addr.topic.abbrs.filter((a) => Object.hasOwn(TOPIC_PLACES, a));
  if (places.length > 0) p.set("places", places.join(","));
  return `/w/${slug}/settings/alerts?${p.toString()}#topics`;
}

export function topicExportHref(slug: string, addr: TopicAddress): string {
  const query = topicQuery(addr).toString();
  return `/w/${slug}/insights/topics/export${query ? `?${query}` : ""}`;
}
