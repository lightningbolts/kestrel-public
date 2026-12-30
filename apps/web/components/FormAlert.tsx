// A form action's refusal, read from ?error= after the action's redirect (K-324, decision 0397).
// Unlike the ?done= toast it stays on the page until the next submit, which leaves for a new
// address, and it is announced at once (role="alert"). Server-safe: no hooks.
export function FormAlert({ message }: { message: string | undefined }) {
  if (!message) return null;
  return (
    <p className="error" role="alert" data-form-error="">
      {message}
    </p>
  );
}
