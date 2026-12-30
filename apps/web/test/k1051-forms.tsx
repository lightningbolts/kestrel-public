// K-1051: the site's other forms with a hint in a field, for test/k1051-folds-hints.test.tsx. The real
// components, except where a server page draws the field itself: there the field stands in the page's
// own form parts and its hint is read from the page's source, so it is the one the reader gets.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ReactNode } from "react";
import { NewDraftForm } from "@/app/w/[ws]/bills/[id]/NewDraftForm";
import { CreateWorkspaceForm } from "@/app/w/CreateWorkspaceForm";
import { MarkFiledForm } from "@/app/w/[ws]/lobbying/MarkFiledForm";
import { AddressForm } from "@/components/AddressForm";
import { KeySettingsView } from "@/components/ai/account/KeySettings";
import { BillFilterPanel } from "@/components/BillFilters";
import { FloorVoteFilterPanel } from "@/components/FloorVoteFilters";
import { FolderToolbar } from "@/components/FolderToolbar";
import { BoxFoot, Field, FormBox } from "@/components/Form";
import { FieldRow } from "@/components/FieldRow";
import { HearingFilterPanel } from "@/components/HearingFilters";
import { LobbyFilters } from "@/components/lobbying/LobbyFilters";
import { NewListForm } from "@/components/NewListForm";
import { OrderFilterPanel } from "@/components/OrderFilters";
import { PeopleFilterPanel } from "@/components/PeopleFilters";
import { RecordPicker } from "@/components/RecordPicker";
import { RulesFilters } from "@/components/rules/RulesFilters";
import { TopicForm } from "@/components/topics/TopicForm";
import { parseBillFilters } from "@/lib/bill-filters";
import { folderQuery } from "@/lib/folderView";

const none = async () => undefined;
const WA = [{ value: "wa", label: "Washington" }];
const CHAMBERS = [{ kind: "lower", name: "House" }, { kind: "upper", name: "Senate" }];
/** The hint of the field `id` in a source file. */
const hintOf = (file: string, id: string) => {
  const src = readFileSync(join(__dirname, "..", file), "utf8");
  const hint = src.slice(src.indexOf(`id="${id}"`)).match(/placeholder="([^"]*)"/)?.[1];
  if (!hint) throw new Error(`${file} has no hint for ${id}`);
  return hint;
};
const bills = () => parseBillFilters({ state: "wa" });
const SLACK = "app/w/[ws]/settings/slack/page.tsx";
const CONN = "components/ConnectionsExplorer.tsx";

export const FORMS: Record<string, () => ReactNode> = {
  address: () => <AddressForm />,
  workspace: () => <CreateWorkspaceForm />,
  draft: () => <NewDraftForm slug="acme" billId="b1" versions={[]} clients={[]} />,
  "new-list": () => <NewListForm slug="acme" workspaceName="Acme" clients={[]} />,
  "mark-filed": () => <MarkFiledForm {...({ action: none, today: "2026-12-24", who: "Dana Ortiz" } as never as Parameters<typeof MarkFiledForm>[0])} />,
  "ai-key": () => <KeySettingsView {...({ ready: true, draft: { provider: "anthropic", model: "", typed: "" }, saved: { provider: "anthropic", model: "claude-haiku-5-5", key: "test-key-abcd" }, status: null, testing: false } as never as Parameters<typeof KeySettingsView>[0])} />,
  bills: () => <BillFilterPanel filters={bills().filters} typed={bills().typed} errors={[]} menus={{ legislatures: WA, chambers: CHAMBERS, sessions: [], billTypes: [], subjects: [], sponsors: [] } as never} sentence="Bills." clearHref={null}>{null}</BillFilterPanel>,
  hearings: () => <HearingFilterPanel state="wa" filters={{ view: "upcoming", chamber: null, committee: null, statuses: [], withBill: false, q: "", from: null, to: null }} typed={{ from: "", to: "" }} errors={[]} menus={{ legislatures: WA, chambers: CHAMBERS, committees: [] } as never} sentence="Hearings." clearHref={null}>{null}</HearingFilterPanel>,
  votes: () => <FloorVoteFilterPanel state="wa" filters={{ q: "", chamber: null, type: null, outcome: null, from: null, to: null } as never} typed={{ from: "", to: "" }} errors={[]} legislatures={WA} currentState="wa" chambers={CHAMBERS} sentence="Votes." clearHref={null}>{null}</FloorVoteFilterPanel>,
  lobbying: () => <LobbyFilters place="wa" places={WA} period="2026-01-01" periodChosen periods={[{ value: "2026", label: "2026" }]} periodValue="2026" issue={null} issues={[]} q={null} sentence="Organizations." clearHref={null}>{null}</LobbyFilters>,
  rules: () => <RulesFilters jurisdictions={WA} filters={{ state: "wa" } as never} agencies={[]} stages={[]} typed={{ state: "wa", title: "", date: "" }} errors={[]} clearHref={null} sentence="Rules." browse={null}>{null}</RulesFilters>,
  orders: () => <OrderFilterPanel current={{}} typed={{ from: "", to: "" }} places={WA} statuses={[]} sorts={[{ value: "new", label: "Newest" }]} sentence="Orders." clearHref={null} errors={[]}>{null}</OrderFilterPanel>,
  people: () => <PeopleFilterPanel className="box filters" current={{}} legislatures={WA} showChamber committees={[]} sorts={[{ value: "name", label: "Name" }]} sentence="Legislators." clearHref={null}>{null}</PeopleFilterPanel>,
  topics: () => <TopicForm />,
  folder: () => <FolderToolbar base="/w/acme/lists/x" query={folderQuery({}, "table")} defaultView="table" chambers={[{ value: "", label: "All chambers" }]} filters={{ owners: [], clients: [] }} />,
  connections: () => (
    <div className="conn-explorer"><div className="conn-controls">
      {["conn-from", "conn-to"].map((id) => <RecordPicker key={id} id={id} label="Record" placeholder={hintOf(CONN, id)} value={null} onPick={() => undefined} />)}
    </div></div>
  ),
  slack: () => (
    <FormBox grid actions={null}>
      <Field label="Channel name" htmlFor="slack-channel"><input id="slack-channel" type="text" placeholder={hintOf(SLACK, "slack-channel")} /></Field>
      <Field label="Webhook URL" htmlFor="slack-url"><input id="slack-url" type="url" placeholder={hintOf(SLACK, "slack-url")} /></Field>
    </FormBox>
  ),
  report: () => <FormBox grid actions={null}><Field label="Name" htmlFor="report-name" span><input id="report-name" type="text" placeholder={hintOf("app/w/[ws]/reports/(index)/page.tsx", "report-name")} /></Field></FormBox>,
  client: () => <div className="box scroll-x"><BoxFoot><form><FieldRow label="New client" htmlFor="client-name" button={<button className="btn">Add client</button>}><input id="client-name" type="text" placeholder={hintOf("app/w/[ws]/settings/clients/page.tsx", "client-name")} /></FieldRow></form></BoxFoot></div>,
  compare: () => <div className="compare-search"><form className="compare-search-form"><label htmlFor="compare-q">Add bill to compare</label><input id="compare-q" type="search" placeholder={hintOf("app/(public)/compare/page.tsx", "compare-q")} /><button className="btn">Search</button></form></div>,
  history: () => <form className="menu-form vh-search" role="search"><input id="vh-q" type="search" placeholder={hintOf("app/w/[ws]/history/page.tsx", "vh-q")} /><button className="btn">Find</button></form>,
};
