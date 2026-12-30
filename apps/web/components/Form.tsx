// The workspace's form parts (K-212, decision 0295): one field, one check box, one form box, and one
// settings tab row, so every settings form has the same label, help line, spacing, and button row.
// Server-safe: no hooks, so a server page and a client form ("use client") can both use them.
import Link from "next/link";
import type { ComponentProps, ReactNode } from "react";
import { ActionForm, type FormAction } from "./ActionForm";

/**
 * A labeled field: the label, the control, then a help line and an error line under it. Pass
 * `htmlFor` for a native control; a MenuSelect names itself, so it gets a plain caption instead.
 */
export function Field({
  label,
  htmlFor,
  help,
  error,
  span,
  children,
}: {
  label: ReactNode;
  htmlFor?: string;
  help?: ReactNode;
  error?: ReactNode;
  /** In a two-column form grid, take both columns. */
  span?: boolean;
  children: ReactNode;
}) {
  const helpId = htmlFor && help ? `${htmlFor}-help` : undefined;
  return (
    <div className={span ? "field span-2" : "field"}>
      {htmlFor ? <label htmlFor={htmlFor}>{label}</label> : <p className="label mt-0">{label}</p>}
      {children}
      {help ? (
        <p id={helpId} className="note field-help">
          {help}
        </p>
      ) : null}
      {error ? (
        <p className="error field-help" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}

/** A check box with its words on the right and an optional help line under them. */
export function CheckField({
  help,
  children,
  ...input
}: Omit<ComponentProps<"input">, "type" | "children"> & { help?: ReactNode; children: ReactNode }) {
  return (
    <label className="check check-field">
      <input type="checkbox" {...input} />
      <span>
        {children}
        {help ? <span className="note check-help">{help}</span> : null}
      </span>
    </label>
  );
}

/**
 * One boxed form: its fields, then a row of buttons under a rule. `grid` lays the fields out in two
 * columns that fold to one at phone width. `inPlace` takes a server action that settles in place
 * (ActionForm, decision 0493) instead of `action`.
 */
export function FormBox({
  actions,
  grid,
  inPlace,
  children,
  ...form
}: Omit<ComponentProps<"form">, "className"> & { actions: ReactNode; grid?: boolean; inPlace?: FormAction }) {
  const body = (
    <>
      {grid ? <div className="form-grid">{children}</div> : children}
      <div className="form-actions">{actions}</div>
    </>
  );
  return inPlace ? (
    <ActionForm className="box pad form-box" {...form} action={inPlace}>
      {body}
    </ActionForm>
  ) : (
    <form className="box pad form-box" {...form}>
      {body}
    </form>
  );
}

/** A box's last row: a small form or a note under a table, separated from it by a rule. */
export function BoxFoot({ children }: { children: ReactNode }) {
  return <div className="box-foot">{children}</div>;
}

/** A member's avatar photo (or initials fallback) in a small circle, beside their name. */
export function Initials({ name, email, avatarUrl }: { name: string | null; email: string; avatarUrl?: string | null }) {
  if (avatarUrl) {
    return (
      <span className="member-initials" aria-hidden="true">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={avatarUrl} alt="" referrerPolicy="no-referrer" />
      </span>
    );
  }
  const src = name?.trim() || email;
  const text = src
    .split(/[\s@.]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]!.toUpperCase())
    .join("");
  return (
    <span className="member-initials" aria-hidden="true">
      {text}
    </span>
  );
}

export type SettingsTab = "members" | "alerts" | "slack";

/**
 * The settings pages' tab row: Members (with clients and billing), Your alerts, and Slack. A client
 * guest sees only Your alerts, so the row is left out for them.
 */
export function SettingsTabs({
  slug,
  current,
  canManage,
  guest,
}: {
  slug: string;
  current: SettingsTab;
  canManage: boolean;
  guest: boolean;
}) {
  if (guest) return null;
  const tabs: { id: SettingsTab; label: string; href: string }[] = [
    { id: "members", label: canManage ? "Members and settings" : "Members", href: `/w/${slug}/settings` },
    { id: "alerts", label: "Your alerts", href: `/w/${slug}/settings/alerts` },
    { id: "slack", label: "Slack", href: `/w/${slug}/settings/slack` },
  ];
  return (
    <nav className="settings-tabs" aria-label="Settings">
      {tabs.map((t) => (
        <Link key={t.id} href={t.href} aria-current={t.id === current ? "page" : undefined}>
          {t.label}
        </Link>
      ))}
    </nav>
  );
}
