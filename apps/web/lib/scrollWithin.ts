// Bring an item into view inside its own scrolling list without scrolling the page. Element
// scrollIntoView also scrolls every scrollable ancestor, the window included, so opening a menu
// near the bottom of the screen used to move the page (design spec section 10, "Stable layout").
export function scrollWithin(list: HTMLElement | null | undefined, item: Element | null | undefined): void {
  if (!list || !item) return;
  const l = list.getBoundingClientRect();
  const i = item.getBoundingClientRect();
  if (i.top < l.top) list.scrollTop -= l.top - i.top;
  else if (i.bottom > l.bottom) list.scrollTop += i.bottom - l.bottom;
}
