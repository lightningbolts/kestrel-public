// Screen-space boxes span every 64px cell they touch, including across the canvas origin.
type Box = { left: number; right: number; top: number; bottom: number };

export class LabelGrid {
  private cells = new Map<number, Box[]>();

  add(box: Box, gap = 0) {
    const b = gap ? {
      left: box.left - gap, right: box.right + gap, top: box.top - gap, bottom: box.bottom + gap,
    } : box;
    for (let y = Math.floor(b.top / 64); y <= Math.floor(b.bottom / 64); y++) {
      for (let x = Math.floor(b.left / 64); x <= Math.floor(b.right / 64); x++) {
        const key = y * 65536 + x;
        const cell = this.cells.get(key);
        if (cell) cell.push(b);
        else this.cells.set(key, [b]);
      }
    }
  }

  hits(b: Box) {
    for (let y = Math.floor(b.top / 64); y <= Math.floor(b.bottom / 64); y++) {
      for (let x = Math.floor(b.left / 64); x <= Math.floor(b.right / 64); x++) {
        const cell = this.cells.get(y * 65536 + x);
        if (!cell) continue;
        for (const a of cell) {
          if (a.left <= b.right && b.left <= a.right && a.top <= b.bottom && b.top <= a.bottom) return true;
        }
      }
    }
    return false;
  }
}
