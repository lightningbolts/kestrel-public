// Saved views of a bill list (K-940, decision 0841): the filters of the page, named, so a reader
// reopens them in one click. Under the filter row: a "Saved views" fold with each view as a plain
// link (it works without scripts and without a mouse), its maker when someone else shared it, and
// for the reader's own views a rename, share, and delete form. "Save these filters" names whatever
// the address holds now. Every panel says where it comes from: the views are this workspace's own
// (app.saved_views), as of the page load. A Server Component: each view's bound Server Action is
// made here so no plain function crosses into a Client Component.
import Link from "next/link";
import { ConfirmButton } from "./ConfirmButton";
import { ActionForm, type FormAction } from "./ActionForm";
import { GrowList } from "./GrowList";
import { SubmitButton } from "./SubmitButton";
import { Swap } from "./Swap";
import { sameView, viewHref } from "@/lib/savedViews";
import { changeViewAction } from "@/lib/actions/savedViews";
import type { SavedView } from "@/lib/data/savedViews";

export function SavedViews({
  base,
  current,
  views,
  canEdit,
  canManage,
  saveAction,
  slug,
  back,
  label = "Saved views",
  empty = "No saved views yet. Set filters above, then save them here.",
  noCurrent = "Set a filter, then name it to keep it.",
  saveLabel = "Save these filters",
  open = false,
  namePlaceholder = "Support, mine",
}: {
  /** The list's own path. */
  base: string;
  /** The query the page holds now, as cleanViewQuery keeps it; "" when no filter is set. */
  current: string;
  views: SavedView[];
  canEdit: boolean;
  canManage: boolean;
  saveAction: FormAction;
  /** The workspace slug and the page's return address for a view's edit form. */
  slug: string;
  back: string;
  /** What the fold is called (saved topics on the topic comparison page). */
  label?: string;
  /** What the fold says when the reader has saved nothing yet. */
  empty?: string;
  /** What the fold says when the page holds no query to save; null hides it. */
  noCurrent?: string | null;
  /** The save button's words. */
  saveLabel?: string;
  /** Open the fold on first render, for saved topics when no topic is typed. */
  open?: boolean;
  /** An example of a name for the new view. */
  namePlaceholder?: string;
}) {
  const openView = views.find((v) => sameView(v.query, current));
  return (
    <details className="saved-views" open={open || undefined}>
      <summary>
        {label}{views.length > 0 ? ` (${views.length})` : ""}
        {openView ? `: ${openView.name}` : ""}
      </summary>
      <GrowList
        className="saved-view-list"
        empty={empty}
        emptyClassName="note saved-view-none"
        rows={views.map((v) => ({
          key: v.id,
          node: (
            <>
              <Link href={viewHref(base, v.query)} scroll={false} aria-current={openView?.id === v.id ? "true" : undefined}>
                {v.name}
              </Link>
              {!v.mine ? <span className="note"> shared by {v.maker ?? "a teammate"}</span> : v.shared ? <span className="note"> shared</span> : null}
              {v.mine || canManage ? (
                <details className="saved-view-edit">
                  <summary>Edit</summary>
                  <ActionForm action={changeViewAction.bind(null, slug, v.id, back)} className="saved-view-form">
                    <label>
                      Name <input name="name" defaultValue={v.name} maxLength={60} required />
                    </label>
                    {canEdit ? (
                      <label className="check">
                        <input type="checkbox" name="shared" value="1" defaultChecked={v.shared} /> Share with the workspace
                      </label>
                    ) : null}
                    <span className="saved-view-buttons">
                      <SubmitButton className="btn small" name="op" value="save">
                        Save
                      </SubmitButton>
                    </span>
                  </ActionForm>
                  {/* Its own form: a delete needs none of the fields above (K-1067). */}
                  <ActionForm action={changeViewAction.bind(null, slug, v.id, back)} className="saved-view-delete">
                    <input type="hidden" name="op" value="delete" />
                    <ConfirmButton action="Delete" thing={`the view "${v.name}"`} detail={v.shared ? "It leaves everyone's saved views." : null} />
                  </ActionForm>
                </details>
              ) : null}
            </>
          ),
        }))}
      />
      <Swap block view={current ? "form" : noCurrent ? "note" : "none"}>
        {current ? (
          <ActionForm action={saveAction} className="saved-view-form">
            <label>
              Name <input name="name" maxLength={60} required placeholder={namePlaceholder} />
            </label>
            {canEdit ? (
              <label className="check">
                <input type="checkbox" name="shared" value="1" /> Share with the workspace
              </label>
            ) : null}
            <SubmitButton className="btn small">{saveLabel}</SubmitButton>
          </ActionForm>
        ) : noCurrent ? (
          <p className="note saved-view-none">{noCurrent}</p>
        ) : null}
      </Swap>
      <p className="source">Source: this workspace&apos;s saved views, as of this page load.</p>
    </details>
  );
}
