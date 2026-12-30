/** Keep source wording when it adds something to the normalized status. */
export function distinctStatus(label: string, source: string) {
  const text = source.trim().toLowerCase();
  return text !== label.toLowerCase() && !(label === "In effect" && /^(active|activ[ao])$/.test(text));
}
