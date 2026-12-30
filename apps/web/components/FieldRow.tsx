// One field and its button (K-452; design spec section 4, "Fields" and "Controls"): the label 6 px
// above, then the field and the button on one 44 px row, the field taking the room left and the
// button wrapping under it when the column is too narrow for both. Every one-field form with its
// own button (a title and Save title, a client menu and Save client, New client and Add client, the
// address and Find my legislators) is drawn by this, so their heights, gaps, and wrapping match.
// Server-safe: no hooks, so a server page and a client form can both use it.
import type { ReactNode } from "react";

export function FieldRow({
  label,
  htmlFor,
  hideLabel = false,
  button,
  className,
  children,
}: {
  /** The field's name, shown above it. */
  label: ReactNode;
  /** The native control's id. Leave it out for a MenuSelect, which names itself; the label is then a caption. */
  htmlFor?: string;
  /** Keep the label for screen readers only (a search field, whose placeholder names it). */
  hideLabel?: boolean;
  /** The button (or buttons) at the end of the row. */
  button: ReactNode;
  className?: string;
  /** The field: an input, a MenuSelect, or a combobox. */
  children: ReactNode;
}) {
  const labelClass = hideLabel ? "sr-only" : undefined;
  return (
    <div className={className ? `field-row ${className}` : "field-row"}>
      {htmlFor ? (
        <label htmlFor={htmlFor} className={labelClass}>
          {label}
        </label>
      ) : (
        <p className={hideLabel ? "sr-only" : "label"}>{label}</p>
      )}
      <div className="field-row-line">
        <div className="field-row-field">{children}</div>
        {button}
      </div>
    </div>
  );
}
