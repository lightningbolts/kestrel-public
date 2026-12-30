/** A read a page can do without: its value, or null when it fails or takes longer than `ms`. */
export function within<T>(read: Promise<T>, ms: number): Promise<T | null> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<null>((resolve) => { timer = setTimeout(() => resolve(null), ms); });
  return Promise.race([read.catch(() => null), late]).finally(() => clearTimeout(timer));
}
