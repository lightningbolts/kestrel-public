// What each state's law says on a topic, policy by policy (K-1070, decision 0934): the headline, the
// map, the states under each answer from most to least restrictive, and every policy side by side.
// The readings are typed data (lib/topics/readings), so the section needs no database and renders at
// once. A state whose law was not read says so and is never counted as having no rule. A topic a
// reader's model compared (K-1082, decision 0940) is drawn the same way from what is stored.
import Link from "next/link";
import { Fragment, type ReactNode } from "react";
import { PhoneRows } from "@/components/PhoneRows";
import { Segmented } from "@/components/Segmented";
import { RevealState } from "@/components/topics/RevealState";
import { TopicStatesMap, type StateShape } from "@/components/topics/TopicStatesMap";
import { statutePath } from "@/lib/data/statutes";
import { formatDate, plural } from "@/lib/format";
import { tilesUrl } from "@/lib/map/tiles";
import { later } from "@/lib/phoneRows";
import { TOPIC_PLACES } from "@/lib/topicAlertKinds";
import { closeStateHref, topicHref, type TopicAddress } from "@/lib/topics/address";
import { COPY } from "@/lib/topics/copy";
import { joinNames } from "@/lib/topics/display";
import { BLANK } from "@/lib/topics/blank";
import { REPORTS, SEVERAL, blankOf, counted, groups, inOrder, lowerLead, otherText, possible, sameOnAll, stateAnswer, type Policy, type PolicyTopic, type Reading } from "@/lib/topics/policies";
import "./topics.css";

const ROWS = 12;

/** The 50 states and D.C., by name. */
const STATES = Object.entries(TOPIC_PLACES)
  .filter(([abbr]) => abbr !== "us" && abbr !== "pr")
  .map(([abbr, name]) => ({ abbr, name }))
  .sort((a, b) => a.name.localeCompare(b.name));
const nameOf = (abbr: string) => TOPIC_PLACES[abbr] ?? abbr.toUpperCase();

/** The address that opens one state's law. */
const lawHref = (addr: TopicAddress, abbr: string) => topicHref(addr, { group: null, state: abbr, page: 1 }, { hash: "#state-law" });

export const currentPolicy = (topic: PolicyTopic, addr: TopicAddress): Policy =>
  topic.policies.find((p) => p.key === addr.policy) ?? topic.policies[0]!;

/** The section a reading rests on, linked where the reader can check it. */
function Cite({ abbr, reading }: { abbr: string; reading: Reading }) {
  if (reading.from === "average") return <>{reading.cite}</>;
  if (reading.from === "code") {
    return <Link href={statutePath(abbr, reading.cite)} prefetch={false}>{reading.cite}</Link>;
  }
  if (reading.from === "crs" || reading.from === "kff") {
    const r = REPORTS[reading.from];
    return <>{reading.cite}, as listed by <a href={r.url} rel="noopener">{r.name}</a></>;
  }
  return <a href={reading.url} rel="noopener">{reading.from === "court" ? `${reading.cite}, court report` : reading.cite}</a>;
}

/** A state's general answer first, then the rules that cover only some, start later or were replaced (K-1221). */
export function Cell({ policy, abbr }: { policy: Policy; abbr: string }) {
  return (
    <>
      <General policy={policy} abbr={abbr} />
      <Others policy={policy} abbr={abbr} />
    </>
  );
}

/** In line with the text of the general answer, where there is one. `full`: each with its own words right under it. */
function Others({ policy, abbr, full = false }: { policy: Policy; abbr: string; full?: boolean }) {
  const flush = stateAnswer(policy, abbr).answer ? "" : " topic-see";
  const line = `topic-basis${flush}${full ? " topic-other" : ""}`;
  return policy.others?.[abbr]?.map((o) => (
    <Fragment key={`${o.lead} ${o.answer} ${o.cite}`}>
      <span className={line}>{otherText(o)} <Link href={statutePath(abbr, o.cite)} prefetch={false}>{o.cite}</Link></span>
      {full ? <q className={`topic-quote${flush}`}>{o.quote}</q> : null}
      {full && o.limit ? <span className={`topic-basis${flush}`}>Words that limit it: {`“${o.limit}”`}</span> : null}
    </Fragment>
  ));
}

function General({ policy, abbr }: { policy: Policy; abbr: string }) {
  const { answer, reading } = stateAnswer(policy, abbr);
  if (!answer) {
    const see = policy.why?.[abbr]?.cite;
    const may = possible(policy, abbr);
    return (
      <>
        <span className="muted">{BLANK[blankOf(policy, abbr)]}</span>
        {may ? <span className="topic-basis topic-see">Possibly: {may}</span> : null}
        {see ? <span className="topic-basis topic-see">See <Link href={statutePath(abbr, see)} prefetch={false}>{see}</Link></span> : null}
      </>
    );
  }
  if (reading?.each) {
    return (
      <>
        <span className="topic-value"><i className={`swatch topic-shade-${answer.shade}`} aria-hidden="true" />{answer.label}</span>
        {reading.each.map((e) => (
          <span key={`${e.answer} ${e.cite}`} className="topic-basis">{e.label}: <Link href={statutePath(abbr, e.cite)} prefetch={false}>{e.cite}</Link>{e.note ? `. ${e.note}` : null}</span>
        ))}
      </>
    );
  }
  return (
    <>
      <span className="topic-value"><i className={`swatch topic-shade-${answer.shade}`} aria-hidden="true" />{reading?.value ?? answer.label}</span>
      {reading ? <span className="topic-basis"><Cite abbr={abbr} reading={reading} /></span> : null}
      {reading?.note ? <span className="topic-basis">{reading.note}</span> : null}
    </>
  );
}

/** One state's law on every policy, under the map it was opened from. */
function StateLaw({ topic, abbr, addr }: { topic: PolicyTopic; abbr: string; addr: TopicAddress }) {
  if (!STATES.some((s) => s.abbr === abbr)) return null;
  const same = sameOnAll(topic, abbr, STATES.map((s) => s.abbr));
  return (
    <div className="topic-law" id="state-law" tabIndex={-1} data-state-law={abbr}>
      <RevealState stamp={abbr} at="state-law" />
      <div className="topic-state-head">
        <h3>{`${nameOf(abbr)}: the law on ${topic.name}`}</h3>
        <Link className="btn small" href={closeStateHref(addr)} prefetch={false} scroll={false} data-keep-scroll="">{COPY.close_state}</Link>
      </div>
      <dl>
        {topic.policies.map((p) => {
          const { reading } = stateAnswer(p, abbr);
          const why = p.why?.[abbr];
          return (
            <div key={p.key}>
              <dt>{p.label}</dt>
              <dd>
                <General policy={p} abbr={abbr} />
                {(reading?.each ? [...new Set(reading.each.map((e) => e.quote))] : reading?.quote ? [reading.quote] : []).map((quote) => <q key={quote} className="topic-quote">{quote}</q>)}
                {possible(p, abbr) ? (
                  <>
                    {why?.quote ? <q className="topic-quote">{why.quote}</q> : null}
                    <span className="topic-basis topic-see">Readings of this section differed, and a third did not settle it. More than one answer may be right. Open it before you rely on any.</span>
                  </>
                ) : null}
                <Others policy={p} abbr={abbr} full />
              </dd>
            </div>
          );
        })}
      </dl>
      <p className="note">
        {same.length > 0
          ? `Same answer on all ${topic.policies.length}: ${joinNames(same.map(nameOf))}.`
          : `No other state read gives the same answer on all ${topic.policies.length}.`}
      </p>
    </div>
  );
}

function Rows({ topic, order, from, to }: { topic: PolicyTopic; order: string[]; from: number; to: number }) {
  return (
    <div className="box scroll-x topic-table-wrap">
      <table className="t k-tbl stack" data-topic-policies="">
        <thead>
          <tr>
            <th scope="col">State</th>
            {topic.policies.map((p) => <th key={p.key} scope="col">{p.label}</th>)}
          </tr>
        </thead>
        <tbody>
          {order.slice(from, to).map((abbr, i) => (
            <tr key={abbr} data-abbr={abbr} {...later(i)}>
              <td data-label=""><strong>{nameOf(abbr)}</strong></td>
              {topic.policies.map((p) => <td key={p.key} data-label={p.label}><Cell policy={p} abbr={abbr} /></td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Said before the map, where it is read, and not only under the tables (K-1185). */
function Caution({ topic, answered }: { topic: PolicyTopic; answered: number }) {
  const g = topic.generated;
  return (
    <div className="topic-caution" role="note">
      <strong>{g?.unchecked ? "Older comparison: some answers are likely wrong" : g?.older ? "Older comparison: does not yet separate narrow or future rules" : "Read by an AI model, not a lawyer"}</strong>
      <p>
        {g ? `${answered} of the ${plural(g.read, "state")} read ${answered === 1 ? "has" : "have"} an answer to this question. A blank never means a state has no rule. ` : "A state not read is never counted as having no rule. "}
        {g?.unchecked ? "It was made under looser rules: relevant law was often missed, and not every answer was fully proved. Do not rely on it. " : g?.older ? "Each answer was checked against its section, but rules that cover only some groups or start later were not yet separated. Open the section before relying on it. " : "An answer can still be wrong or out of date. Open the section and read it before you rely on it. "}
        This is not legal advice.
      </p>
    </div>
  );
}

export function TopicPolicies({ topic, addr, action, proposals }: { topic: PolicyTopic; addr: TopicAddress; action?: ReactNode; /** The bills on the question shown (K-1205). */ proposals?: ReactNode }) {
  const policy = currentPolicy(topic, addr);
  const by = groups(policy, STATES);
  const known = by.filter((g) => g.answer);
  const several = known.some((g) => g.answer!.key === SEVERAL);
  const order = by.flatMap((g) => g.states);
  const shapes: StateShape[] = STATES.map(({ abbr, name }) => {
    const { answer, reading } = stateAnswer(policy, abbr);
    return { abbr, name, value: answer ? (reading?.value ?? answer.label) : [BLANK[blankOf(policy, abbr)], possible(policy, abbr)].filter(Boolean).join(", possibly: "), shade: answer?.shade ?? "none", unknown: !answer, href: lawHref(addr, abbr) };
  });
  const apart = topic.policies.some((p) => p.others);
  const blanks = by.flatMap((g) => (g.blank ? [g.blank] : []));
  const keys = [
    ...inOrder(policy).map((a) => ({ key: a.key, label: a.label, swatch: a.shade === "none" ? "tile-empty" : `map-${a.shade}` })),
    ...(blanks.length > 0 ? [{ key: "unread", label: blanks.length > 1 ? "No answer; the lists below say why" : BLANK[blanks[0]!], swatch: "topic-unread", noData: true }] : []),
  ];
  const state = (abbr: string): ReactNode => {
    const { answer, reading } = stateAnswer(policy, abbr);
    const others = policy.others?.[abbr];
    return (
      <li key={abbr}>
        <Link href={lawHref(addr, abbr)} prefetch={false}>{nameOf(abbr)}</Link>
        {reading && answer && reading.value !== answer.label && reading.value !== answer.plain ? <span>{reading.value}</span> : null}
        {!answer && possible(policy, abbr) ? <span>{`Possibly: ${possible(policy, abbr)}`}</span> : null}
        {others?.length ? <span>{others.map(otherText).join("; ")}</span> : null}
      </li>
    );
  };
  return (
    <section className="section panel topic-policies" data-in-place="" aria-labelledby="topic-policies-title">
      <div className="section-head k-head">
        <h2 id="topic-policies-title">{policy.question}</h2>
        <div data-hold-nav="">
          <Segmented
            label="Policy"
            current={policy.key}
            options={topic.policies.map((p, i) => ({ value: p.key, label: p.label, href: topicHref(addr, { policy: i === 0 ? null : p.key }), ...(p.standing === "emerging" ? { note: "Emerging" } : {}) }))}
          />
        </div>
      </div>
      {policy.standing ? (
        <p className="topic-standing">
          <strong className="topic-tag">{policy.standing === "emerging" ? "Emerging question" : "Settled question"}</strong>
          {policy.standing === "emerging"
            ? "Few of the states sampled had law on this, and many legislatures have bills on it. Expect blanks below."
            : "Most of the states sampled have law on this."}
        </p>
      ) : null}
      <h3 className="topic-part">What the law says today</h3>
      <p className="topic-verdict">
        {known.length === 0 ? "No state read so far answers this" : null}
        {counted(policy, by).map((g, i) => (
          <span key={g.answer.key}>
            {i > 0 ? "; " : null}
            {g.states.length === 1 && topic.generated
              // The model words its answers for a count of states, which one state cannot take.
              ? <><strong>1 state</strong>{`: ${lowerLead(g.answer.label)}`}</>
              : <><strong>{i === 0 ? plural(g.states.length, "state") : g.states.length}</strong> {g.answer.short}</>}
          </span>
        ))}
        .
      </p>
      {policy.help ? <p className="note">{policy.help}</p> : null}
      <Caution topic={topic} answered={known.reduce((n, g) => n + g.states.length, 0)} />
      {action}
      <TopicStatesMap
        tilesUrl={tilesUrl()}
        states={shapes}
        title={policy.label}
        label={`${policy.question} Map of the states; the lists after it give the same answers.`}
        keys={keys}
        fallback={<p className="note">The map cannot be drawn here. The lists below hold the same answers.</p>}
      />
      {addr.state ? <StateLaw key={addr.state} topic={topic} abbr={addr.state} addr={addr} /> : null}
      <div className="topic-groups">
        {by.map((g) => (
          <div key={g.answer?.key ?? `blank-${g.blank}`} data-answer={g.answer?.key ?? g.blank}>
            <h3>
              <i className={`swatch topic-shade-${g.answer?.shade ?? "unread"}`} aria-hidden="true" />
              {g.answer?.label ?? BLANK[g.blank!]} <span className="muted">{g.states.length}{several && g.answer && g.answer.key !== SEVERAL ? ", this one only" : ""}</span>
            </h3>
            <ul>{g.states.map(state)}</ul>
          </div>
        ))}
      </div>
      {proposals}
      <h3 className="topic-every">Every policy, state by state</h3>
      <PhoneRows total={ROWS} noun="states">
        <Rows topic={topic} order={order} from={0} to={ROWS} />
      </PhoneRows>
      <details className="more topic-rest">
        <summary>{`Show ${order.length - ROWS} more states`}</summary>
        <Rows topic={topic} order={order} from={ROWS} to={order.length} />
      </details>
      {topic.generated ? (
        <p className="source">
          {`Law read by ${joinNames([...topic.generated.models])}, a reader's own AI model, from the state codes Kestrel holds; latest state read ${formatDate(topic.readOn)}. ${topic.generated.read} of the ${topic.generated.held} codes held have been read. `}
          {topic.generated.unchecked
            ? "Every quote was found word for word in the section it names, but nothing checked that the section decides the question. "
            : `Every quote was found word for word in the section it names, and each answer is one the model gave at least twice: once from all the sections found, once from that section alone without being told its first answer, and once more where those two differed. The same model can still make the same mistake twice. "${BLANK.nothing}" means the search found no section with the question's words; "${BLANK.none}" means sections were read and none decides it; "${BLANK.unsettled}" means its readings differed or an answer failed a check: what the law may say is named, with a link to the section, and is in no count and no color on the map. ${apart ? `Rules that cover only some people, bodies or cases, that start later or were replaced, or that were not confirmed to cover all are shown beside their states and are not counted as the state's general rule. ` : ""}`}
          {"None of these means the state has no rule. Court rulings, agency rules and local law are not read. This is not legal advice."}
        </p>
      ) : <p className="source">
        {`Law read ${formatDate(topic.readOn)} by an AI model from the codes Kestrel holds and official state sites; every quote was checked against its source. `}
        {`Where a report is named: ${REPORTS.crs.name} as of ${formatDate(REPORTS.crs.asOf)}, ${REPORTS.kff.name} as of ${formatDate(REPORTS.kff.asOf)}. `}
        Courts can change these rules at any time. This is not legal advice.
      </p>}
    </section>
  );
}
