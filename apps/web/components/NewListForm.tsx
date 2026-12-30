// "New list" (design spec section 7): a name and, in a workspace with clients, "List for", the
// workspace itself or one current client (K-387, decision 0456). The folder tree shows it to
// editors, and so does a client's empty folder, with "List for" set to that client. MenuSelect
// keeps its value in a hidden input, so the form works without scripts. With scripts, a refusal
// shows under the form and the new list opens without a reload (decision 0493). A refusal at the
// Free plan's one list also offers the Advocate plan under the form (K-913, decision 0814).
import { createListAction } from "@/lib/actions/workspace";
import { workspaceHolder } from "@/lib/data/lists";
import { MenuSelect } from "./MenuSelect";
import { SubmitButton } from "./SubmitButton";
import { LimitUpgradeForm, type UpgradeViewer } from "./UpgradePrompt";

export function NewListForm({
  slug,
  workspaceName,
  clients,
  clientId = "",
  inputId = "new-list",
  className,
  viewer = null,
}: {
  slug: string;
  workspaceName: string;
  /** The workspace's current clients; none hides "List for". */
  clients: { id: string; name: string }[];
  /** The holder chosen at first: "" for the workspace, or a client's id. */
  clientId?: string;
  /** The name field's id, unique on the page. */
  inputId?: string;
  /** "form-row" lays it out as one row of controls on a page (K-465); the folder tree stacks it. */
  className?: string;
  /** Who is reading, for the upgrade offer. Both callers pass it; null shows a link to Plan and billing. */
  viewer?: UpgradeViewer;
}) {
  return (
    <LimitUpgradeForm action={createListAction.bind(null, slug)} slug={slug} viewer={viewer} className={className}>
      <label htmlFor={inputId}>New list</label>
      <input id={inputId} type="text" name="name" placeholder="List name" required maxLength={120} />
      {clients.length > 0 ? (
        <MenuSelect
          name="clientId"
          label="List for"
          // A narrow tree breaks the label before "(the workspace)", never inside it (K-927).
          options={[{ value: "", label: workspaceHolder(workspaceName).replace(/ workspace\)$/, "\u00a0workspace)") }, ...clients.map((c) => ({ value: c.id, label: c.name }))]}
          defaultValue={clientId}
        />
      ) : null}
      <SubmitButton className="btn">Create list</SubmitButton>
    </LimitUpgradeForm>
  );
}
