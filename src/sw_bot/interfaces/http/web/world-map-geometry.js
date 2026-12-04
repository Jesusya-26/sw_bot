const SQRT3 = Math.sqrt(3);

export const DIRECTIONS = [[1, 0], [1, -1], [0, -1], [-1, 0], [-1, 1], [0, 1]];
export const EDGE_CORNERS = [[0, 1], [5, 0], [4, 5], [3, 4], [2, 3], [1, 2]];
export const RIVER_HALF_WIDTH = [0, .039, .066, .094];
export const RIVER_COLORS = {bank: "#25495b", water: "#65a9c5", light: "#a8d4dc"};
export const DEFAULT_CAMERA_PITCH = 56 * Math.PI / 180;
const CORNER_OFFSETS = [[SQRT3 / 2, -.5], [SQRT3 / 2, .5], [0, 1],
  [-SQRT3 / 2, .5], [-SQRT3 / 2, -.5], [0, -1]];

export const BIOME_COLORS = Object.freeze({
  coniferous: "#466757", desert: "#ccab6d", farmland: "#a99a62", forest: "#788650",
  jungle: "#4e8057", plains: "#a1a468", rocky: "#978a73", snow: "#cccbbd",
  savanna: "#ada266", steppe: "#b29f64", swamp: "#7e916f", tundra: "#929d8b",
});
const WATER_COLORS = {ocean: "#456a78", sea: "#4f7884", lake: "#569097", pond: "#648e88"};

export function cellKey(q, r) {
  return `${q},${r}`;
}

function indexCells(cells) {
  return new Map(cells.map((cell) => [cellKey(cell.q, cell.r), cell]));
}

function neighboringEdges(byKey, {q, r}) {
  const edges = [];
  for (const [direction, [dq, dr]] of DIRECTIONS.entries()) {
    const key = cellKey(q + dq, r + dr);
    const cell = byKey.get(key);
    if (cell) edges.push({key, cell, direction});
  }
  return edges;
}

export function riverEdgeSegments(cells) {
  const byKey = indexCells(cells);
  const segments = [];
  for (const [key, {q, r, rivers}] of byKey) {
    for (const [index, [first, second]] of EDGE_CORNERS.entries()) {
      const width = rivers?.[index];
      if (!width) continue;
      const [dq, dr] = DIRECTIONS[index];
      // The editor stores both copies of a shared edge.
      if (index >= 3 && byKey.get(cellKey(q + dq, r + dr))?.rivers?.[index - 3]) continue;
      segments.push({key, first, second, width});
    }
  }
  return segments;
}

export function oasisShores(cells) {
  const byKey = indexCells(cells);
  const shores = [];
  for (const cell of cells) {
    if (cell.water !== "lake" || cell.feature !== "oasis") continue;
    for (const {key, cell: neighbor, direction} of neighboringEdges(byKey, cell)) {
      if (neighbor.surface !== "land") continue;
      const [first, second] = EDGE_CORNERS[(direction + 3) % 6];
      shores.push({key, first, second});
    }
  }
  return shores;
}

export function waterfallSites(cells) {
  const byKey = indexCells(cells);
  const sites = [];
  for (const [key, cell] of byKey) {
    if (cell.feature !== "waterfall") continue;
    const neighbors = neighboringEdges(byKey, cell);
    const shore = neighbors.find(({cell: neighbor}) => neighbor.water === "lake" && neighbor.elevation !== cell.elevation)
      || neighbors.find(({cell: neighbor}) => neighbor.surface === "water" && neighbor.elevation < cell.elevation);
    const downhill = neighbors.filter(({cell: neighbor}) => neighbor.elevation < cell.elevation);
    const edge = shore || downhill.find(({direction}) => cell.rivers?.[direction])
      || downhill.sort((a, b) => a.cell.elevation - b.cell.elevation)[0];
    if (!edge) continue;
    const [first, second] = EDGE_CORNERS[edge.direction];
    sites.push({key, neighborKey: edge.key, first, second, fromNeighbor: edge.cell.elevation > cell.elevation});
  }
  return sites;
}

export function groundDelta(dx, dy, scale, yaw = 0, pitch = Math.PI / 2) {
  const right = dx / scale;
  const down = dy / (scale * Math.sin(pitch));
  const sine = Math.sin(yaw);
  const cosine = Math.cos(yaw);
  return {x: right * cosine + down * sine, y: down * cosine - right * sine};
}

export function mapCenter(hex, q, r) {
  return {
    x: hex.origin.x + SQRT3 * hex.radius * (q + r / 2),
    y: hex.origin.y + 1.5 * hex.radius * r,
  };
}

export function hexCorners(hex, q, r) {
  const center = mapCenter(hex, q, r);
  return CORNER_OFFSETS.map(([dx, dy]) => ({x: center.x + dx * hex.radius, y: center.y + dy * hex.radius}));
}

export function cellAtPoint(hex, x, y) {
  const dx = (x - hex.origin.x) / hex.radius;
  const dy = (y - hex.origin.y) / hex.radius;
  const q = dx / SQRT3 - dy / 3;
  const r = dy * 2 / 3;
  const s = -q - r;
  let roundedQ = Math.round(q) || 0;
  let roundedR = Math.round(r) || 0;
  const roundedS = Math.round(s) || 0;
  const errorQ = Math.abs(roundedQ - q);
  const errorR = Math.abs(roundedR - r);
  const errorS = Math.abs(roundedS - s);
  if (errorQ > errorR && errorQ > errorS) roundedQ = -roundedR - roundedS;
  else if (errorR > errorS) roundedR = -roundedQ - roundedS;
  return {q: roundedQ || 0, r: roundedR || 0};
}

export function mapBounds(hex, cells) {
  const bounds = {minX: Infinity, minY: Infinity, maxX: -Infinity, maxY: -Infinity};
  for (const cell of cells) {
    const {x, y} = mapCenter(hex, cell.q, cell.r);
    const halfWidth = hex.radius * SQRT3 / 2;
    bounds.minX = Math.min(bounds.minX, x - halfWidth);
    bounds.minY = Math.min(bounds.minY, y - hex.radius);
    bounds.maxX = Math.max(bounds.maxX, x + halfWidth);
    bounds.maxY = Math.max(bounds.maxY, y + hex.radius);
  }
  return bounds;
}

export function mixColor(from, to, weight) {
  const first = Number.parseInt(from.slice(1), 16);
  const second = Number.parseInt(to.slice(1), 16);
  const channels = [16, 8, 0].map((shift) => {
    const a = (first >> shift) & 255;
    const b = (second >> shift) & 255;
    return Math.round(a + (b - a) * weight).toString(16).padStart(2, "0");
  });
  return `#${channels.join("")}`;
}

export function landColor(cell) {
  return BIOME_COLORS[cell.biome] || BIOME_COLORS.plains;
}

export function waterColor(cell) {
  const depth = Math.min(1, Math.max(0, (cell.depth || 0) / 650));
  const surface = cell.feature === "oasis" ? "#4da9a0" : (WATER_COLORS[cell.water] || WATER_COLORS.sea);
  return mixColor(surface, "#253d53", depth * .86);
}

export function countryColor(cell, territory) {
  const base = landColor(cell);
  const color = territory?.color;
  return /^#[0-9a-f]{6}$/i.test(color || "") ? mixColor(base, color, .80) : mixColor(base, "#a2a08c", .68);
}
