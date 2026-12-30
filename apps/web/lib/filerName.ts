// A filer's name as filed, less the trailing "*" Washington's PDC puts on some firms (K-1029). For
// display only: stored names, keys and links keep the name as filed.
export function displayFiler(name: string): string {
  return name.replace(/\s*\*+\s*$/, "");
}
