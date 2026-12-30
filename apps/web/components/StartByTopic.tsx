// Two ways into an empty workspace (K-966): start from a topic and a legislature, or paste bill
// numbers. The topic start is a plain GET form, so its choices sit in the address and it works
// without scripts. The suggestions stream in behind a Suspense boundary from K-951's interpreter
// and topicBills (open bills only); the reader ticks bills and optionally saves a topic alert.
import Link from "next/link";
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { ActionForm } from "@/components/ActionForm";
import { SourceLine } from "@/components/SourceLine";
import { StageBar } from "@/components/StageBar";
import { SubmitButton } from "@/components/SubmitButton";
import { requireUserId } from "@/lib/auth";
import { inWorkspace, NotFound } from "@/lib/db";
import { emailAllowed } from "@/lib/data/followAlerts";
import { addBillsById } from "@/lib/data/lists";
import { LimitReached } from "@/lib/data/limits";
import { ChooseFirst } from "@/lib/data/personal";
import {
  checkStartSelection,
  MAX_START_LEGISLATURES,
  parseStartQuery,
  readStartSuggestions,
  resolveStartList,
  startAlertDraft,
  startHref,
  StartTopicRefused,
  topicPageHref,
  type StartErrorCode,
  type StartJurisdiction,
  type StartQuery,
  type StartSuggestions,
} from "@/lib/data/startTopics";
import { saveTopicAlert, TopicAlertRefused } from "@/lib/data/topicAlerts";
import { formatDate } from "@/lib/format";
import { isInPlace, settled, type Settled } from "@/lib/inPlace";
import { live } from "@/lib/live/notify";
import { isStage } from "@/lib/stages";
import { COPY as TOPIC_COPY, fill } from "@/lib/topics/copy";
import { termsInWords } from "@/lib/topics/address";
import { joinNames } from "@/lib/topics/display";
import { interpretTopic, type Topic } from "@/lib/topics/interpret";
import { isTopicPlace, TOPIC_PLACES } from "@/lib/topicAlertKinds";

export const START_COPY = {
  heading: "Start with a topic",
  intro: "Choose one or more legislatures and describe a topic in plain words.",
  legislature: "Legislatures",
  topic: "Topic",
  topicPlaceholder: "prescription drugs",
  examplesLead: "Try:",
  find: "Find bills",
  loadingIn: "Finding open bills in {places}...",
  loading: "Finding open bills...",
  loadError: "Could not load open bills. Try again.",
  emptyTopic: "Enter a topic in plain words, such as prescription drugs.",
  noTopic: "That does not describe a topic. Try different words.",
  chooseLegislature: "Choose at least one legislature.",
  invalidLegislature: "Choose a legislature from the list.",
  maxLegislatures: "Choose up to 4 legislatures.",
  maxTen: "Select up to 10 bills.",
  chooseFromList: "Choose bills from the list.",
  chooseOne: "Select at least one bill or check the alert box.",
  tickAlert: "Check the box to save the topic alert.",
  noOpenZero: "No open bills match this topic in {places}.",
  noOpenOne: "1 open bill matches this topic in {places}.",
  noOpenMany: "{n} open bills match this topic in {places}.",
  showingSome: "Showing {shown} of {n} open bills.",
  endedLink: "See ended bills for this topic",
  alertChoice: "Alert me when a new bill on this topic is filed in {places}.",
  add: "Add selected bills",
  saveAlert: "Save topic alert",
  destination: "Selected bills go to the workspace list, not a client list.",
  billColumn: "Bill",
  stageColumn: "Stage",
  actionColumn: "Last action",
  chooseBill: "Choose {bill}",
  already: "Every selected bill is already on that list.",
  alertSavedBell:
    "Topic alert saved. Kestrel will send a bell alert as soon as a new bill on this topic is filed in {places}.",
  alertSavedEmail:
    "Topic alert saved. Kestrel will send a bell alert and an email as soon as a new bill on this topic is filed in {places}.",
  chooseList: "Choose a list from the menu.",
  invalidList: "That list is gone or you do not have access.",
  chooseAlertPlace: "Choose a state or Congress for the alert.",
  alertRefused: "That topic alert could not be saved.",
  overLimit: "Not added, because the Free plan tracks up to 25 bills.",
  noAccess: "That workspace is gone or you do not have access.",
  roleNoAccess: "Your role does not allow this change.",
  failed: "Could not add bills. Check the list and your edit access.",
} as const;

export const START_ERRORS: Record<StartErrorCode, string> = {
  emptyTopic: START_COPY.emptyTopic,
  noTopic: START_COPY.noTopic,
  chooseLegislature: START_COPY.chooseLegislature,
  invalidLegislature: START_COPY.invalidLegislature,
  maxLegislatures: START_COPY.maxLegislatures,
  maxTen: START_COPY.maxTen,
  chooseOne: START_COPY.chooseOne,
  tickAlert: START_COPY.tickAlert,
  chooseFromList: START_COPY.chooseFromList,
  chooseList: START_COPY.chooseList,
  invalidList: START_COPY.invalidList,
  chooseAlertPlace: START_COPY.chooseAlertPlace,
  alertRefused: START_COPY.alertRefused,
  overLimit: START_COPY.overLimit,
  noAccess: START_COPY.noAccess,
  roleNoAccess: START_COPY.roleNoAccess,
  failed: START_COPY.failed,
};

/** A few example topics, each a link to the same GET start with the current legislatures. */
export const START_EXAMPLES = ["prescription drugs", "housing", "short-term rentals", "school meals"] as const;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function first(v: string | string[] | undefined): string | null {
  const s = Array.isArray(v) ? v[0] : v;
  return typeof s === "string" && s ? s : null;
}

function placeNames(abbrs: readonly string[], jurisdictions: readonly StartJurisdiction[]): string {
  const byAbbr = new Map(jurisdictions.map((j) => [j.abbr, j.name] as const));
  const names = abbrs.map((a) => byAbbr.get(a) ?? TOPIC_PLACES[a] ?? a.toUpperCase()).filter(Boolean);
  return names.length ? joinNames(names) : "the chosen legislatures";
}

function savingEmail(plan: string): boolean {
  return emailAllowed(plan);
}

export type StartByTopicProps = {
  slug: string;
  workspace: string;
  path: string;
  jurisdictions: StartJurisdiction[];
  query?: StartQuery;
  plan?: string;
  listId?: string | null;
  /** True only after the page checked that this user's matching alert exists. */
  alertSaved?: boolean;
  /** Tests hold the otherwise public read open to prove streaming. */
  loadSuggestions?: (opts: { topic: Topic; abbrs: readonly string[] }) => Promise<StartSuggestions>;
};

function StartLoading({ places }: { places: string }) {
  return (
    <div className="start-topic-loading" role="status" aria-busy="true" data-start-loading="">
      <p className="note">{fill(START_COPY.loadingIn, { places })}</p>
    </div>
  );
}

async function StartTopicResults(
  props: Omit<StartSuggestionsViewProps, "suggestions"> & {
    load: (opts: { topic: Topic; abbrs: readonly string[] }) => Promise<StartSuggestions>;
  },
) {
  let suggestions: StartSuggestions;
  try {
    suggestions = await props.load({ topic: props.topic, abbrs: props.abbrs });
  } catch {
    return (
      <p className="error" role="alert" data-start-load-error="">
        {START_COPY.loadError}
      </p>
    );
  }
  return <StartSuggestionsView {...props} suggestions={suggestions} />;
}

export function StartByTopic({
  slug,
  workspace,
  path,
  jurisdictions,
  query = {},
  plan = "public",
  listId = null,
  alertSaved = false,
  loadSuggestions,
}: StartByTopicProps) {
  const parsed = parseStartQuery(query, jurisdictions);
  const listParam = first(query.list);
  const keepPaste = first(query.paste) === "1";
  const errorCode = first(query.startError);
  const startError =
    errorCode && Object.hasOwn(START_ERRORS, errorCode) ? START_ERRORS[errorCode as StartErrorCode] : null;
  const noteCode = first(query.startNote);
  const startNote = noteCode === "already" ? START_COPY.already : null;
  const places = placeNames(parsed.abbrs, jurisdictions);
  const exampleAbbrs = parsed.abbrs.length
    ? parsed.abbrs
    : parsed.defaultAbbr
      ? [parsed.defaultAbbr]
      : [];
  const selectedSummary = parsed.abbrs.length
    ? placeNames(parsed.abbrs, jurisdictions)
    : START_COPY.chooseLegislature;
  const savedMessage = fill(
    savingEmail(plan) ? START_COPY.alertSavedEmail : START_COPY.alertSavedBell,
    { places },
  );
  const load =
    loadSuggestions ??
    ((opts: { topic: Topic; abbrs: readonly string[] }) =>
      readStartSuggestions({ topic: opts.topic, abbrs: opts.abbrs }));

  const startedError = !parsed.started
    ? null
    : parsed.tooManyLegislatures
      ? START_COPY.maxLegislatures
      : parsed.invalidLegislature
        ? START_COPY.invalidLegislature
        : parsed.abbrs.length === 0
          ? START_COPY.chooseLegislature
          : parsed.rawTopic.trim() === ""
            ? START_COPY.emptyTopic
            : parsed.topic.parts.length === 0 || !parsed.topic.bills
              ? START_COPY.noTopic
              : null;
  const hasResults = parsed.started && !startedError;

  return (
    <section className="start-by-topic section" aria-labelledby="start-topic-head">
      <h3 id="start-topic-head">{START_COPY.heading}</h3>
      <p className="note">{START_COPY.intro}</p>
      {alertSaved ? (
        <p className="note" role="status" data-start-saved="alert">
          {savedMessage}
        </p>
      ) : null}
      {startError ? (
        <p className="error" role="alert" data-start-error="">
          {startError}
        </p>
      ) : null}
      {startNote ? (
        <p className="note" role="status" data-start-note="">
          {startNote}
        </p>
      ) : null}
      <form method="get" action={path} className="start-topic-form">
        <input type="hidden" name="start" value="topic" />
        {listParam ? <input type="hidden" name="list" value={listParam} /> : null}
        {keepPaste ? <input type="hidden" name="paste" value="1" /> : null}
        <details className="more start-legislatures mb-4">
          <summary>
            {START_COPY.legislature}: {selectedSummary}
          </summary>
          <div className="check-list">
            {jurisdictions.map((j) => (
              <label key={j.id} className="check">
                <input
                  type="checkbox"
                  name="legislature"
                  value={j.abbr}
                  defaultChecked={parsed.abbrs.includes(j.abbr)}
                />
                <span>{j.name}</span>
              </label>
            ))}
          </div>
        </details>
        <div className="field">
          <label htmlFor="start-topic-topic">{START_COPY.topic}</label>
          <input
            id="start-topic-topic"
            name="topic"
            type="text"
            defaultValue={parsed.rawTopic}
            maxLength={200}
            placeholder={START_COPY.topicPlaceholder}
          />
        </div>
        <p className="note">
          {START_COPY.examplesLead}{" "}
          {START_EXAMPLES.map((example, i) => (
            <span key={example}>
              {i > 0 ? " · " : null}
              <Link
                href={startHref(path, {
                  topic: example,
                  abbrs: exampleAbbrs,
                  list: listParam,
                  paste: keepPaste,
                })}
              >
                {example}
              </Link>
            </span>
          ))}
        </p>
        <button type="submit" className={hasResults ? "btn" : "btn primary"}>
          {START_COPY.find}
        </button>
      </form>
      {startedError ? (
        <p className="error" role="alert" data-start-topic-error="">
          {startedError}
        </p>
      ) : null}
      {hasResults ? (
        <Suspense key={`${parsed.rawTopic}\u0001${parsed.abbrs.join(",")}`} fallback={<StartLoading places={places} />}>
          <StartTopicResults
            slug={slug}
            workspace={workspace}
            path={path}
            plan={plan}
            jurisdictions={jurisdictions}
            query={query}
            listId={listId}
            rawTopic={parsed.rawTopic}
            topic={parsed.topic}
            abbrs={parsed.abbrs}
            load={load}
          />
        </Suspense>
      ) : null}
    </section>
  );
}

export type StartSuggestionsViewProps = {
  slug: string;
  workspace: string;
  path: string;
  plan: string;
  jurisdictions: StartJurisdiction[];
  query: StartQuery;
  listId: string | null;
  rawTopic: string;
  topic: Topic;
  abbrs: string[];
  suggestions: StartSuggestions;
};

export function StartSuggestionsView({
  slug,
  workspace,
  path,
  plan,
  jurisdictions,
  query,
  listId,
  rawTopic,
  topic,
  abbrs,
  suggestions,
}: StartSuggestionsViewProps) {
  void plan;
  void workspace;
  void query;
  const places = placeNames(abbrs, jurisdictions);
  const canAlert = abbrs.length > 0 && abbrs.every(isTopicPlace);
  const countText =
    suggestions.totalOpen === 0
      ? fill(START_COPY.noOpenZero, { places })
      : suggestions.totalOpen === 1
        ? fill(START_COPY.noOpenOne, { places })
        : fill(START_COPY.noOpenMany, { n: String(suggestions.totalOpen), places });
  const showing =
    suggestions.rows.length < suggestions.totalOpen
      ? fill(START_COPY.showingSome, {
          shown: String(suggestions.rows.length),
          n: String(suggestions.totalOpen),
        })
      : null;
  const openHref = topicPageHref(slug, topic, abbrs, "open");
  const endedHref = topicPageHref(slug, topic, abbrs, "ended");
  const few = suggestions.totalOpen <= 1;
  const byAbbr = new Map(jurisdictions.map((j) => [j.abbr, j.name] as const));
  const hasRows = suggestions.rows.length > 0;

  async function submit(form: FormData): Promise<Settled> {
    "use server";
    const user = await requireUserId(`/w/${slug}`);
    const inPlace = isInPlace(form);
    const raw = String(form.get("topic") ?? "");
    const parsed = interpretTopic(raw);
    const cleanAbbrs = [
      ...new Set(
        form
          .getAll("legislature")
          .filter((v): v is string => typeof v === "string")
          .map((v) => v.trim().toLowerCase())
          .filter(Boolean),
      ),
    ];
    const intent = String(form.get("intent") ?? "add") === "alert" ? "alert" : "add";
    const alertOn = form.get("alert") === "on" || intent === "alert";
    const ids = [
      ...new Set(
        form
          .getAll("bill")
          .filter((v): v is string => typeof v === "string" && v.length > 0),
      ),
    ];
    const listRaw = String(form.get("list") ?? "").trim() || null;
    const back = (extra: { error?: StartErrorCode; saved?: "alert"; note?: "already" } = {}) =>
      startHref(path, { topic: raw, abbrs: cleanAbbrs, list: listRaw, paste: true, ...extra });
    const refuse = (code: StartErrorCode, message?: string): Settled => {
      const text = message ?? START_ERRORS[code];
      if (inPlace) return settled({ error: text });
      redirect(back({ error: code }));
    };

    let canEdit: boolean;
    try {
      canEdit = await inWorkspace(user, slug, async (tx) => tx.ws.canEdit, { readOnly: true });
    } catch (error) {
      if (error instanceof NotFound) return refuse("noAccess", START_COPY.noAccess);
      return refuse("failed");
    }
    if (!canEdit) return refuse("roleNoAccess");

    if (!parsed.bills || parsed.parts.length === 0) {
      return refuse(raw.trim() === "" ? "emptyTopic" : "noTopic");
    }
    if (cleanAbbrs.length === 0) return refuse("chooseLegislature");
    if (cleanAbbrs.length > MAX_START_LEGISLATURES) return refuse("maxLegislatures");
    if (ids.length > 10) return refuse("maxTen");
    if (ids.some((id) => !UUID.test(id))) return refuse("chooseFromList");
    const alertAllowed = cleanAbbrs.every(isTopicPlace);
    const saveAlert = alertOn && alertAllowed;
    const wantBills = intent !== "alert" && ids.length > 0;
    if (intent === "alert" && !saveAlert) return refuse("chooseAlertPlace");
    if (intent !== "alert" && ids.length === 0 && !saveAlert) {
      return refuse(alertOn ? "chooseAlertPlace" : "chooseOne");
    }

    let found: string[];
    let billsOk = true;
    try {
      const checked = await checkStartSelection({
        topic: parsed,
        ids: wantBills ? ids : [],
        abbrs: cleanAbbrs,
      });
      found = checked.found;
      billsOk = checked.billsOk;
    } catch {
      return refuse("failed");
    }
    if (found.length !== cleanAbbrs.length) return refuse("invalidLegislature");
    if (!billsOk) return refuse("chooseFromList");

    const token = crypto.randomUUID();
    let outcome: {
      added: { added: string[]; already: string[]; overLimit: string[]; clientId: string | null } | null;
      savedAlert: boolean;
      targetListId: string | null;
    };
    try {
      const changes = live();
      outcome = await inWorkspace(
        user,
        slug,
        changes.bind(async (tx) => {
          if (!tx.ws.canEdit) throw new StartTopicRefused("Viewers cannot add bills.", "roleNoAccess");
          let added = null;
          let targetListId: string | null = null;
          if (wantBills) {
            targetListId = await resolveStartList(tx, listRaw);
            const r = await addBillsById(tx, targetListId, ids, token);
            added = {
              added: r.added,
              already: r.already,
              overLimit: r.overLimit,
              clientId: r.clientId,
            };
          }
          let savedAlert = false;
          if (saveAlert) {
            const draft = startAlertDraft(raw, parsed, cleanAbbrs);
            await saveTopicAlert(tx, null, draft);
            savedAlert = true;
          }
          return { added, savedAlert, targetListId };
        }),
      );
      if (outcome.added?.added.length && outcome.targetListId) {
        await changes.send("track", [outcome.targetListId], { client: outcome.added.clientId });
      }
    } catch (error) {
      if (error instanceof StartTopicRefused) return refuse(error.code, error.message);
      if (error instanceof ChooseFirst) return refuse("chooseList", START_COPY.chooseList);
      if (error instanceof LimitReached) return refuse("overLimit", error.message);
      if (error instanceof TopicAlertRefused) return refuse("alertRefused", error.message);
      if (error instanceof NotFound) return refuse("noAccess", START_COPY.noAccess);
      if (error instanceof Error && /row-level security|permission denied/i.test(error.message)) {
        return refuse("roleNoAccess", START_COPY.roleNoAccess);
      }
      return refuse("failed");
    }

    revalidatePath(`/w/${slug}`, "layout");
    const added = outcome.added;
    const addedCount = added?.added.length ?? 0;
    const alreadyCount = added?.already.length ?? 0;
    const over = added?.overLimit.length
      ? `Not added, because the Free plan tracks up to 25 bills: ${added.overLimit.join(", ")}.`
      : null;

    if (addedCount > 0) {
      const parts = [`${addedCount} ${addedCount === 1 ? "bill" : "bills"} added`];
      if (outcome.savedAlert) parts.push("topic alert saved");
      if (alreadyCount > 0) parts.push(`${alreadyCount} already on the list`);
      if (over) parts.push(over);
      let message = `${parts.join("; ")}.`;
      if (outcome.savedAlert) message += " Undo removes the bills only, not the topic alert.";
      const table = new URLSearchParams({ view: "table" });
      if (over) table.set("error", over);
      const to = `/w/${slug}?${table.toString()}`;
      if (inPlace) {
        return {
          ok: true,
          message,
          undo: { slug, token, kind: "bulk" },
          to,
        };
      }
      const landing = new URLSearchParams({ view: "table", done: message });
      if (over) landing.set("error", over);
      redirect(`/w/${slug}?${landing.toString()}`);
    }

    if (outcome.savedAlert) {
      const to = back({
        saved: "alert",
        error: over ? "overLimit" : undefined,
        note: alreadyCount > 0 && !over ? "already" : undefined,
      });
      if (inPlace) return { ok: true, message: "", to };
      redirect(to);
    }
    if (over) return refuse("overLimit", over);
    if (alreadyCount > 0) {
      if (inPlace) return settled({ done: START_COPY.already });
      redirect(back({ note: "already" }));
    }
    return refuse("chooseOne");
  }

  return (
    <div className="start-topic-results">
      <p data-start-count={suggestions.totalOpen} data-start-no-open={suggestions.totalOpen === 0 ? "" : undefined}>
        {suggestions.totalOpen === 0 ? countText : (
          <Link href={openHref} prefetch={false}>
            {countText}
          </Link>
        )}
      </p>
      {showing ? (
        <p className="note">
          <Link href={openHref} prefetch={false}>
            {showing}
          </Link>
        </p>
      ) : null}
      <p>{fill(TOPIC_COPY.searched_for, { terms: termsInWords(topic.parts) })}</p>
      <SourceLine sources={suggestions.sources} timeZone={suggestions.timeZone} />
      {few ? (
        <p className="note">
          <Link href={endedHref} prefetch={false}>
            {START_COPY.endedLink}
          </Link>
        </p>
      ) : null}
      {hasRows || canAlert ? (
        <ActionForm action={submit} className="start-topic-choice">
          <input type="hidden" name="topic" value={rawTopic} />
          {abbrs.map((abbr) => (
            <input key={abbr} type="hidden" name="legislature" value={abbr} />
          ))}
          {listId ? <input type="hidden" name="list" value={listId} /> : null}
          {hasRows ? (
            <div className="box scroll-x">
              <table className="t stack">
                <thead>
                  <tr>
                    <th scope="col">{START_COPY.billColumn}</th>
                    <th scope="col">{START_COPY.stageColumn}</th>
                    <th scope="col">{START_COPY.actionColumn}</th>
                  </tr>
                </thead>
                <tbody>
                  {suggestions.rows.map((b) => (
                    <tr key={b.id}>
                      <td data-label={START_COPY.billColumn} className="start-bill-td">
                        <div className="start-bill-cell">
                          <input
                            type="checkbox"
                            name="bill"
                            value={b.id}
                            aria-label={fill(START_COPY.chooseBill, { bill: b.identifier })}
                          />
                          <div className="start-bill-main">
                            <Link className="bill-no" href={`/w/${slug}/bills/${b.id}`}>
                              {b.identifier}
                            </Link>
                            <span>{b.title}</span>
                            <span className="note">
                              {byAbbr.get(b.abbr) ?? TOPIC_PLACES[b.abbr] ?? b.abbr.toUpperCase()}
                            </span>
                          </div>
                        </div>
                      </td>
                      <td data-label={START_COPY.stageColumn}>
                        {isStage(b.stage) ? <StageBar stage={b.stage} abbr={b.abbr} /> : b.stage}
                      </td>
                      <td data-label={START_COPY.actionColumn}>
                        {b.lastActionOn ? <time dateTime={b.lastActionOn}>{formatDate(b.lastActionOn)}</time> : null}
                        {b.lastAction ? <span className="note"> {b.lastAction}</span> : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
          {hasRows && canAlert ? (
            <label className="check mt-4">
              <input type="checkbox" name="alert" value="on" />
              <span>{fill(START_COPY.alertChoice, { places })}</span>
            </label>
          ) : null}
          {!hasRows && canAlert ? (
            <p className="note">{fill(START_COPY.alertChoice, { places })}</p>
          ) : null}
          {hasRows ? <p className="note">{START_COPY.destination}</p> : null}
          <div className="row">
            {hasRows ? (
              <SubmitButton className="btn primary" name="intent" value="add">
                {START_COPY.add}
              </SubmitButton>
            ) : canAlert ? (
              <SubmitButton className="btn primary" name="intent" value="alert">
                {START_COPY.saveAlert}
              </SubmitButton>
            ) : null}
          </div>
        </ActionForm>
      ) : null}
    </div>
  );
}
