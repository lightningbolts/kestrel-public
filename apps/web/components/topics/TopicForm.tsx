// The topic search field (K-951): a plain GET form to the topic comparison page, with the six
// example links under it. Works without scripts; the page's own field classes match /bills.
import Form from "next/form";
import Link from "next/link";
import { COPY, TOPIC_EXAMPLES } from "@/lib/topics/copy";
import { TOPIC_PATH } from "@/lib/topics/address";

export function TopicForm({
  defaultValue = "",
  hiddenState,
  basePath = TOPIC_PATH,
  inPlace = false,
}: {
  defaultValue?: string;
  /** A legislature's abbreviation, carried to the topic page from its dashboard. */
  hiddenState?: string;
  /** Where the form posts: the public page or a workspace page. */
  basePath?: string;
  /** The box is on the page it searches. */
  inPlace?: boolean;
}) {
  const exampleHref = (example: string) => {
    const p = new URLSearchParams();
    p.set("q", example);
    if (hiddenState) p.set("state", hiddenState);
    return `${basePath}?${p.toString()}`;
  };
  const fields = (
    <>
      {hiddenState ? <input type="hidden" name="state" value={hiddenState} /> : null}
      <div className="row bill-search">
        <label htmlFor="topic-q" className="sr-only">
          {COPY.box_label}
        </label>
        <input
          id="topic-q"
          name="q"
          type="text"
          defaultValue={defaultValue}
          maxLength={200}
          placeholder={COPY.box_placeholder}
          className="grow"
        />
        <button className="btn" type="submit">
          {COPY.box_button}
        </button>
      </div>
    </>
  );
  return (
    <div className="topic-form-wrap">
      {/* In place on the topic page where scripts run, so the results stream in under the box and the
          reader keeps their place; elsewhere, and without scripts, a plain GET to it (K-1064). */}
      {inPlace ? (
        <Form action={basePath} scroll={false} data-keep-scroll="" className="topic-form" role="search">
          {fields}
        </Form>
      ) : (
        <form method="get" action={basePath} className="topic-form" role="search">
          {fields}
        </form>
      )}
      {/* The examples teach the empty box; beside a search they are three more links to skip (K-1063). */}
      {defaultValue ? null : (
      <p className="topic-tries">
        {TOPIC_EXAMPLES.map((example, i) => (
          <span key={example}>
            {i > 0 ? " · " : null}
            <Link href={exampleHref(example)} scroll={!inPlace}>{example}</Link>
          </span>
        ))}
      </p>
      )}
    </div>
  );
}
