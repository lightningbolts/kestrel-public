// Display only, after paragraph offsets and edits have been resolved. Leave identifiers,
// decimal references, initials and links alone. Keep compound labels such as (a6) intact.
export function displayBillText(text: string): string {
  return text.replace(/\S+/g, (word) => {
    if (/[:@/]|\.(?:gov|org|com|edu|net|us)\b/i.test(word)) return word;
    return word
      .replace(/([a-z]{3,}\.)(?=[a-zA-Z]{3})/g, "$1 ")
      .replace(/([.;:])(?=\([a-z]\d*\))/gi, "$1 ")
      .replace(/(\([a-z]\d*\))(?=[A-Za-z]{2})/gi, "$1 ");
  });
}
