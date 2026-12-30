// One equal square per state, D.C., and Puerto Rico, placed roughly where each sits, on a 12 by 8
// grid (decision 0061). The dashboards map moved to MapLibre (decision 0082); the home page still
// shows other states on this tile map (design spec section 9, decision 0125).

/** [abbr, column, row] */
export const STATE_TILES: readonly (readonly [string, number, number])[] = [
  ["ak", 0, 0], ["me", 11, 0],
  ["vt", 10, 1], ["nh", 11, 1],
  ["wa", 1, 2], ["id", 2, 2], ["mt", 3, 2], ["nd", 4, 2], ["mn", 5, 2], ["il", 6, 2], ["wi", 7, 2],
  ["mi", 8, 2], ["ny", 9, 2], ["ri", 10, 2], ["ma", 11, 2],
  ["or", 1, 3], ["nv", 2, 3], ["wy", 3, 3], ["sd", 4, 3], ["ia", 5, 3], ["in", 6, 3], ["oh", 7, 3],
  ["pa", 8, 3], ["nj", 9, 3], ["ct", 10, 3],
  ["ca", 1, 4], ["ut", 2, 4], ["co", 3, 4], ["ne", 4, 4], ["mo", 5, 4], ["ky", 6, 4], ["wv", 7, 4],
  ["va", 8, 4], ["md", 9, 4], ["de", 10, 4],
  ["az", 2, 5], ["nm", 3, 5], ["ks", 4, 5], ["ar", 5, 5], ["tn", 6, 5], ["nc", 7, 5], ["sc", 8, 5],
  ["dc", 9, 5],
  ["ok", 4, 6], ["la", 5, 6], ["ms", 6, 6], ["al", 7, 6], ["ga", 8, 6],
  ["hi", 0, 7], ["tx", 4, 7], ["fl", 9, 7], ["pr", 11, 7],
];

export const TILE_COLUMNS = 12;
export const TILE_ROWS = 8;
