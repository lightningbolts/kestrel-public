// The browser's own "Please fill out this field" bubble, drawn as the site's field error instead
// (K-964, decision 0863). When the browser refuses a submit, it fires `invalid` at every field that
// fails, then draws its bubble on the first one that no handler cancelled. One delegated listener
// takes each `invalid` no page handler cancelled (the sign-in form words its own line), cancels it,
// and writes the browser's message under the field in the site's error style (`.error.field-help`,
// as Field draws a server error), linked to the field by aria-describedby. The first refused field
// gets focus, as the browser would give it. The line goes when the reader edits the field or the
// field becomes valid.
//
// It never decides what is valid and never submits or stops a submit: `invalid` fires only when the
// browser has already refused one, and it fires the same events whether or not this runs. Without
// scripts the browser's own bubble stays.

const MARK = "data-k-error";

type Shown = { line: HTMLElement; before: string | null };

/** The element the error line goes after: past a label, check row or wrapper around the field. */
export function lineAnchor(field: Element): Element {
  return field.closest("label, .addr-combo, .date-pick, .sel") ?? field;
}

/** The field's aria-describedby with the error line's id added, or taken away. */
export function describedBy(before: string | null, id: string, add: boolean): string | null {
  const ids = (before ?? "").split(/\s+/).filter((x) => x && x !== id);
  if (add) ids.push(id);
  return ids.length ? ids.join(" ") : null;
}

type Field = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;
const isField = (t: EventTarget | null): t is Field =>
  t instanceof HTMLInputElement || t instanceof HTMLSelectElement || t instanceof HTMLTextAreaElement;

export function installFieldErrors(): () => void {
  const shown = new Map<Field, Shown>();
  let batch: Field[] = [];
  let n = 0;

  function clear(field: Field) {
    const s = shown.get(field);
    if (!s) return;
    shown.delete(field);
    s.line.remove();
    const next = describedBy(field.getAttribute("aria-describedby"), s.line.id, false);
    // Put back exactly what the field had.
    if (s.before === null && next === null) field.removeAttribute("aria-describedby");
    else field.setAttribute("aria-describedby", s.before ?? next ?? "");
    field.removeAttribute("aria-invalid");
    field.removeAttribute(MARK);
  }

  function say(field: Field) {
    const message = field.validationMessage;
    if (!message) return;
    // A radio group says it once, on its first radio.
    if (field instanceof HTMLInputElement && field.type === "radio" && field.name) {
      for (const f of shown.keys()) if (f instanceof HTMLInputElement && f.type === "radio" && f.name === field.name && f.form === field.form) return;
    }
    let s = shown.get(field);
    if (!s) {
      const line = document.createElement("p");
      line.className = "error field-help k-field-error";
      line.id = `k-field-error-${++n}`;
      s = { line, before: field.getAttribute("aria-describedby") };
      shown.set(field, s);
      lineAnchor(field).after(line);
      field.setAttribute("aria-describedby", describedBy(s.before, line.id, true) ?? line.id);
      field.setAttribute("aria-invalid", "true");
      field.setAttribute(MARK, "");
    }
    s.line.textContent = message;
  }

  const onInvalid = (e: Event) => {
    const field = e.target;
    if (!isField(field)) return;
    // Decide after the page's own handlers on the field have run: a handler that cancelled the event
    // has said it its own way. Listeners added to the target during capture run after its own.
    field.addEventListener(
      "invalid",
      (late) => {
        if (late.defaultPrevented) return;
        late.preventDefault();
        say(field);
        batch.push(field);
        if (batch.length === 1) {
          setTimeout(() => {
            const first = batch[0];
            batch = [];
            if (first && first.isConnected && document.activeElement !== first) first.focus();
          }, 0);
        }
      },
      { once: true },
    );
  };

  const onEdit = (e: Event) => {
    if (shown.size === 0) return;
    if (isField(e.target)) clear(e.target);
    for (const f of [...shown.keys()]) if (!f.isConnected || f.validity.valid) clear(f);
  };

  document.addEventListener("invalid", onInvalid, true);
  document.addEventListener("input", onEdit, true);
  document.addEventListener("change", onEdit, true);
  return () => {
    document.removeEventListener("invalid", onInvalid, true);
    document.removeEventListener("input", onEdit, true);
    document.removeEventListener("change", onEdit, true);
    for (const f of [...shown.keys()]) clear(f);
  };
}
