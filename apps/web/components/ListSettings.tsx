// Rename or archive a list, from the list's own page (K-949). Only an editor gets these controls;
// viewers and client guests see neither, and the server actions refuse them as well. Archiving
// asks nothing: it sets archived_at, keeps every bill and position, and the toast offers Undo.
import { archiveListAction, renameListAction } from "@/lib/actions/workspace";
import { LIST_NAME_MAX } from "@/lib/data/lists";
import { ActionForm } from "./ActionForm";
import { CardMenu } from "./CardMenu";
import { SubmitButton } from "./SubmitButton";

export function ListSettings({ slug, list }: { slug: string; list: { id: string; name: string } }) {
  const inputId = `list-name-${list.id}`;
  return (
    <CardMenu className="list-settings" label="Rename or archive">
      <div className="list-settings-panel">
        <ActionForm action={renameListAction.bind(null, slug, list.id)} className="list-rename-form">
          <label htmlFor={inputId}>
            List name
            <input id={inputId} name="name" type="text" defaultValue={list.name} maxLength={LIST_NAME_MAX} required />
          </label>
          <SubmitButton className="btn small">Rename</SubmitButton>
        </ActionForm>
        <ActionForm action={archiveListAction.bind(null, slug, list.id)} className="list-archive-form">
          <SubmitButton className="btn small danger">Archive list</SubmitButton>
        </ActionForm>
      </div>
    </CardMenu>
  );
}
