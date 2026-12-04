import {
  BufferAttribute, BufferGeometry, CanvasTexture, Color, DoubleSide, DynamicDrawUsage,
  LineBasicMaterial, LineSegments, Mesh, MeshBasicMaterial, OrthographicCamera,
  Raycaster, SRGBColorSpace, Scene, Vector2, Vector3, WebGLRenderer,
} from "./three-atlas-0.187.0.min.js";
import {
  DEFAULT_CAMERA_PITCH, DIRECTIONS, EDGE_CORNERS, RIVER_COLORS, RIVER_HALF_WIDTH,
  cellKey, countryColor, hexCorners, landColor, mapBounds, mapCenter,
  oasisShores, riverEdgeSegments, waterfallSites, waterColor,
} from "./world-map-geometry.js";
import {addBuildingModel, hasBuildingModel} from "./world-map-3d-buildings.js";

const CORNER_LATTICE = [[1, -1], [1, 1], [0, 2], [-1, 1], [-1, -1], [0, -2]];
const FACES = EDGE_CORNERS.flatMap(([i, j]) => [
  [7 + i, 1 + j, 1 + i], [7 + i, 7 + j, 1 + j], [0, 7 + j, 7 + i],
]);
const RELIEF = {
  hills: {inset: .45, summit: .31, shoulder: .23, uneven: .055, facets: .10},
  plateau: {inset: .54, summit: .53, shoulder: .53, uneven: 0, facets: .78},
  cliffs: {inset: .54, summit: .65, shoulder: .59, uneven: .11, facets: .83, ridgeDrift: .045},
  mountains: {inset: .40, summit: 1.11, shoulder: .44, uneven: .26, facets: .59, ridgeDrift: .15},
  volcano: {inset: .36, summit: .55, shoulder: 1.11, uneven: .10, facets: .79},
};
const SUN = new Vector3(-.61, .66, -.44).normalize();
const SHADE_STRENGTH = {landscape: 1.06, countries: .70};
const RIVER_BANDS = [
  {width: 1, lift: .011, color: RIVER_COLORS.bank},
  {width: .72, lift: .014, color: RIVER_COLORS.water},
  {width: .20, lift: .017, color: RIVER_COLORS.light},
];
const SELECTION_BANDS = [
  [0, .21, "#463c30"], [.21, .78, "#ffe0a1"], [.78, 1, "#463c30"],
];

function shadeFactor(value, layer) {
  return Math.max(.44, 1 + value * SHADE_STRENGTH[layer]);
}

function cellRandom(q, r, seed) {
  let state = seed ^ Math.imul(q, 73856093) ^ Math.imul(r, 19349663);
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 4294967296;
  };
}

function buildSurface(data, falls) {
  const {hex, cells} = data;
  const peak = cells.reduce((highest, cell) => Math.max(highest, cell.elevation), 1);
  // Recorded elevations set a continuous base. The inset profiles exaggerate the landforms at atlas scale.
  const heightScale = Math.min(12 / hex.metersPerUnit, 1.1 * hex.radius / peak);
  const sharedCorners = new Map();
  const records = cells.map((cell, index) => {
    const {q, r, elevation} = cell;
    const {x, y} = mapCenter(hex, q, r);
    const isWater = cell.surface === "water";
    const corners = hexCorners(hex, q, r).map((point, cornerIndex) => {
      const [dx, dy] = CORNER_LATTICE[cornerIndex];
      const key = cellKey(2 * q + r + dx, 3 * r + dy);
      if (!sharedCorners.has(key)) {
        sharedCorners.set(key, {
          point: new Vector3(point.x, 0, point.y), normal: new Vector3(),
          landTotal: 0, landCount: 0, waterTotal: 0, waterCount: 0,
        });
      }
      const corner = sharedCorners.get(key);
      if (isWater) {
        corner.waterTotal += elevation;
        corner.waterCount++;
      } else {
        corner.landTotal += elevation;
        corner.landCount++;
      }
      return corner;
    });
    return {
      cell, index, isWater, corners, key: cellKey(q, r),
      center: new Vector3(x, elevation, y), normal: new Vector3(),
    };
  });
  for (const corner of sharedCorners.values()) {
    // Use one position on both sides of an edge. A shore inherits the water surface level.
    const elevation = corner.waterCount
      ? corner.waterTotal / corner.waterCount
      : corner.landTotal / corner.landCount;
    corner.point.y = elevation * heightScale;
  }

  const byKey = new Map(records.map((record) => [record.key, record]));
  const fallsByKey = new Map(falls.map((site) => [site.key, site]));
  const forward = new Vector3();
  const backward = new Vector3();
  for (const record of records) {
    const {cell, center, corners, isWater, normal} = record;
    record.neighbors = DIRECTIONS.map(([dq, dr]) => byKey.get(cellKey(cell.q + dq, cell.r + dr)));
    const profile = isWater ? undefined : RELIEF[cell.relief];
    const random = cellRandom(cell.q, cell.r, 0x276b19);
    const amount = hex.radius * (.91 + random() * .18);
    center.y *= heightScale;
    const inner = corners.map(({point}) => {
      const inset = profile ? profile.inset * (.85 + random() * .30) : .5;
      const innerPoint = center.clone().lerp(point, inset);
      if (profile) innerPoint.y = center.y + amount * (profile.shoulder + (random() - .5) * profile.uneven);
      return {point: innerPoint, normal: new Vector3()};
    });
    const summit = center.clone();
    if (profile) summit.y += amount * profile.summit;
    if (profile?.ridgeDrift) {
      const bearing = random() * TURN;
      const shift = amount * profile.ridgeDrift * (.38 + random() * .62);
      summit.x += Math.cos(bearing) * shift;
      summit.z += Math.sin(bearing) * shift;
    }
    const fall = fallsByKey.get(record.key);
    if (fall) {
      record.waterfallEdge = corners[fall.first].point.clone().lerp(corners[fall.second].point, .5);
      for (const index of [fall.first, fall.second]) {
        const edge = corners[index].point;
        inner[index].point.y = edge.y + hex.radius * (fall.fromNeighbor ? -.30 : .43);
      }
    }
    record.inner = inner;
    record.vertices = [{point: summit, normal}, ...corners, ...inner];
    center.y = profile?.ridgeDrift ? terrainHeight(record, center.x, center.z) : summit.y;
    record.facets = profile?.facets ?? 0;
    if (isWater) continue;

    for (const [i, j, k] of FACES) {
      const [a, b, c] = [record.vertices[i], record.vertices[j], record.vertices[k]];
      const face = forward.subVectors(b.point, a.point).cross(backward.subVectors(c.point, a.point));
      a.normal.add(face);
      b.normal.add(face);
      c.normal.add(face);
    }
  }
  for (const {normal} of sharedCorners.values()) normal.normalize();
  for (const record of records) {
    record.normal.normalize();
    for (const {normal} of record.inner) normal.normalize();
  }
  return {records, byKey};
}

function createTerrain(records, territories) {
  const territoriesById = new Map(territories.map((territory) => [territory.id, territory]));
  const vertexCount = records.length * FACES.length * 3;
  const positions = new Float32Array(vertexCount * 3);
  const uv = new Float32Array(vertexCount * 2);
  const shade = new Float32Array(vertexCount);
  const landscape = new Float32Array(positions.length);
  const countries = new Float32Array(positions.length);
  const landscapeColor = new Color();
  const countriesColor = new Color();
  const forward = new Vector3();
  const backward = new Vector3();
  let vertexIndex = 0;
  for (const {cell, isWater, vertices, facets} of records) {
    const landscapeStyle = isWater ? waterColor(cell) : landColor(cell);
    landscapeColor.set(landscapeStyle);
    countriesColor.set(isWater ? landscapeStyle : countryColor(cell, territoriesById.get(cell.territoryId)));
    for (const face of FACES) {
      const [a, b, c] = face.map((index) => vertices[index].point);
      const directLight = forward.subVectors(b, a).cross(backward.subVectors(c, a)).normalize().dot(SUN);
      for (const index of face) {
        const {point, normal} = vertices[index];
        const i = vertexIndex * 3;
        const hillshade = isWater ? 0 : normal.dot(SUN) * (1 - facets) + directLight * facets - SUN.y;
        const naturalLight = shadeFactor(hillshade, "landscape");
        const politicalLight = shadeFactor(hillshade, "countries");
        point.toArray(positions, i);
        // Each texture converts these world coordinates using its raster extent.
        uv[vertexIndex * 2] = point.x;
        uv[vertexIndex * 2 + 1] = -point.z;
        shade[vertexIndex++] = hillshade;
        landscape[i] = landscapeColor.r * naturalLight;
        landscape[i + 1] = landscapeColor.g * naturalLight;
        landscape[i + 2] = landscapeColor.b * naturalLight;
        countries[i] = countriesColor.r * politicalLight;
        countries[i + 1] = countriesColor.g * politicalLight;
        countries[i + 2] = countriesColor.b * politicalLight;
      }
    }
  }

  const geometry = new BufferGeometry();
  const colors = new BufferAttribute(landscape.slice(), 3).setUsage(DynamicDrawUsage);
  geometry.setAttribute("position", new BufferAttribute(positions, 3));
  geometry.setAttribute("uv", new BufferAttribute(uv, 2));
  geometry.setAttribute("color", colors);
  const mesh = new Mesh(geometry, new MeshBasicMaterial({vertexColors: true, side: DoubleSide}));
  return {mesh, colors, shade, palettes: {landscape, countries}};
}

function createMapLines(records, radius) {
  const grid = [];
  const coasts = [];
  const borders = [];
  const rimPositions = [];
  const rimColors = [];
  const rimOwners = [];
  const color = new Color();
  for (const record of records) {
    EDGE_CORNERS.forEach(([i, j], direction) => {
      const neighbor = record.neighbors[direction];
      if (neighbor && neighbor.index < record.index) return;
      const {point: a} = record.corners[i];
      const {point: b} = record.corners[j];
      grid.push(a.x, a.y + radius * .003, a.z, b.x, b.y + radius * .003, b.z);
      if (neighbor ? record.isWater !== neighbor.isWater : !record.isWater) {
        coasts.push(a.x, a.y + radius * .005, a.z, b.x, b.y + radius * .005, b.z);
      }
      if (neighbor && !record.isWater && !neighbor.isWater && record.cell.territoryId !== neighbor.cell.territoryId) {
        borders.push(a.x, a.y + radius * .007, a.z, b.x, b.y + radius * .007, b.z);
      }
      if (!neighbor) {
        const base = Math.min(a.y, b.y, 0) - .19 * radius;
        color.set(record.isWater ? waterColor(record.cell) : landColor(record.cell)).multiplyScalar(.61);
        rimPositions.push(a.x, a.y, a.z, b.x, b.y, b.z, a.x, base, a.z,
          b.x, b.y, b.z, b.x, base, b.z, a.x, base, a.z);
        for (let i = 0; i < 6; i++) rimColors.push(color.r, color.g, color.b);
        rimOwners.push(record.index, record.index);
      }
    });
  }
  const lines = (points, color, opacity) => {
    const geometry = new BufferGeometry();
    geometry.setAttribute("position", new BufferAttribute(new Float32Array(points), 3));
    return new LineSegments(geometry, new LineBasicMaterial({color, opacity, transparent: true, depthWrite: false}));
  };
  return {
    grid: lines(grid, "#243830", .32),
    coasts: lines(coasts, "#c2b28b", .64),
    borders: lines(borders, "#463c30", .68),
    rim: coloredMesh(rimPositions, rimColors),
    rimOwners,
  };
}

function coloredMesh(positions, colors, indices) {
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(new Float32Array(positions), 3));
  geometry.setAttribute("color", new BufferAttribute(new Float32Array(colors), 3));
  if (indices) geometry.setIndex(indices);
  return new Mesh(geometry, new MeshBasicMaterial({vertexColors: true, side: DoubleSide}));
}

function terrainHeight({vertices, center}, x, z) {
  for (const [i, j, k] of FACES) {
    const a = vertices[i].point;
    const b = vertices[j].point;
    const c = vertices[k].point;
    const bx = b.x - a.x;
    const bz = b.z - a.z;
    const cx = c.x - a.x;
    const cz = c.z - a.z;
    const dx = x - a.x;
    const dz = z - a.z;
    const area = bx * cz - bz * cx;
    const u = (dx * cz - dz * cx) / area;
    const v = (bx * dz - bz * dx) / area;
    if (u >= -1e-6 && v >= -1e-6 && u + v <= 1 + 1e-6) return a.y + u * (b.y - a.y) + v * (c.y - a.y);
  }
  return center.y;
}

const TREES = {
  forest: {count: 5, height: .41, spread: .14, colors: ["#557849", "#648653", "#718c53"],
    crowns: [[[.30, .45], [.55, 1], [.77, .88], [1, 0]]]},
  coniferous: {count: 5, height: .48, spread: .125, colors: ["#345f51", "#3b6d58", "#4c795e"],
    crowns: [[[.29, 1], [.80, 0]], [[.56, .77], [1, 0]]]},
  swamp: {count: 3, height: .31, spread: .13, colors: ["#567257", "#607e58", "#73835e"],
    crowns: [[[.46, .60], [.72, 1], [1, 0]]]},
};
const WOOD = new Color("#927253");
const WALL = new Color("#d3b680");
const RUIN = new Color("#b09573");
const ROOF = ["#b17153", "#a55d49", "#936c51"].map((color) => new Color(color));
const CITY_ROOF = ["#665f70", "#736878", "#8f776c"].map((color) => new Color(color));
const PALM = new Color("#4d8147");
const TURN = Math.PI * 2;
const JUNGLE_CANOPY = ["#377956", "#4b9461", "#659d58", "#81a953"].map((color) => new Color(color));
const JUNGLE_LEAF = ["#377b53", "#78aa58", "#a4bf68"].map((color) => new Color(color));
const FIELD_SOIL = new Color("#97723c");
const FIELD_CROPS = ["#f3bf52", "#ffd46e", "#f5ca67", "#e9ab4e"].map((color) => new Color(color));
const FIELD_SHADE = ["#bb8234", "#d7993b", "#d49b48", "#c58a34"].map((color) => new Color(color));

function crownRing(x, y, z, radius, sides, rotation) {
  if (!radius) return [new Vector3(x, y, z)];
  return Array.from({length: sides}, (_, index) => {
    const angle = rotation + index / sides * TURN;
    return new Vector3(x + Math.cos(angle) * radius, y, z + Math.sin(angle) * radius);
  });
}

function addBelt(lower, upper, color, addFace) {
  for (let i = 0; i < lower.length; i++) {
    const j = (i + 1) % lower.length;
    addFace(lower[i], upper[i] ?? upper[0], lower[j], color);
    if (upper.length > 1) addFace(lower[j], upper[i], upper[j], color);
  }
}

function addTrees(record, radius, profile, count, random, addFace) {
  const rotation = random() * TURN;
  const fallDirection = record.waterfallEdge?.clone().sub(record.center).setY(0).normalize();
  for (let index = 0; index < count; index++) {
    const angle = rotation + (index + (random() - .5) * .6) / count * TURN;
    const distance = radius * (.39 + random() * .24);
    const x = record.center.x + Math.cos(angle) * distance;
    const z = record.center.z + Math.sin(angle) * distance;
    if (fallDirection && fallDirection.x * Math.cos(angle) + fallDirection.z * Math.sin(angle) > .79) continue;
    const ground = terrainHeight(record, x, z);
    const height = radius * profile.height * (.78 + random() * .48);
    const width = radius * profile.spread * (.82 + random() * .35);
    const spin = random() * TURN;
    const color = new Color(profile.colors[index % profile.colors.length]);
    const stem = crownRing(x, ground - radius * .055, z, width * .19, 5, spin);
    const top = crownRing(x, ground + height * (profile.crowns[0][0][0] + .14), z, width * .11, 5, spin);
    addBelt(stem, top, WOOD, addFace);
    for (const crown of profile.crowns) {
      const rings = crown.map(([rise, spread]) => crownRing(x, ground + height * rise, z, width * spread, 5, spin));
      for (let i = 1; i < rings.length; i++) addBelt(rings[i - 1], rings[i], color, addFace);
    }
  }
}

function addJungle(record, radius, occupied, random, addFace) {
  const {center} = record;
  const count = occupied ? 6 : 13;
  const rotation = random() * TURN;
  for (let index = 0; index < count; index++) {
    const angle = rotation + (index + random() * .52) / count * TURN;
    const distance = radius * (occupied ? .56 + random() * .11 : .21 + random() * .43);
    const x = center.x + Math.cos(angle) * distance;
    const z = center.z + Math.sin(angle) * distance;
    const y = terrainHeight(record, x, z);
    const palm = index % 3 === 0;
    const height = radius * ((palm ? .51 : .17) + random() * .23);
    const lean = radius * (random() - .5) * .17;
    const top = new Vector3(x + lean, y + height, z);
    const spin = random() * TURN;
    addBelt(
      crownRing(x, y - radius * .024, z, radius * .023, 5, spin),
      crownRing(top.x, top.y, z, radius * .011, 5, spin), WOOD, addFace,
    );
    if (!palm) {
      const width = radius * (.15 + random() * .10);
      const color = JUNGLE_CANOPY[index % JUNGLE_CANOPY.length];
      const lower = crownRing(top.x, top.y - height * .46, z, width * .50, 7, spin);
      const shoulder = crownRing(top.x, top.y - height * .12, z, width, 7, spin);
      const crown = crownRing(top.x + lean * .4, top.y + height * .07, z, width * .73, 7, spin);
      addBelt(lower, shoulder, color, addFace);
      addBelt(shoulder, crown, color, addFace);
      addBelt(crown, [new Vector3(top.x + lean * .55, top.y + height * .15, z)], color, addFace);
      continue;
    }

    // Broad arched fronds give the taller trees a shape distinct from the canopy below.
    for (let leaf = 0; leaf < 8; leaf++) {
      const bearing = spin + leaf * TURN / 8 + random() * .17;
      const length = radius * (.18 + random() * .11);
      const dx = Math.cos(bearing);
      const dz = Math.sin(bearing);
      const point = (along, across, lift) => new Vector3(
        top.x + length * (dx * along - dz * across), top.y + length * lift,
        top.z + length * (dz * along + dx * across),
      );
      const spine = point(.57, 0, .14);
      const left = point(.55, -.17, -.02);
      const right = point(.55, .17, -.02);
      const tip = point(1, 0, -.26);
      addFace(top, spine, left, JUNGLE_LEAF[0]);
      addFace(top, right, spine, JUNGLE_LEAF[1]);
      addFace(left, spine, tip, JUNGLE_LEAF[1]);
      addFace(right, tip, spine, JUNGLE_LEAF[2]);
    }
  }
}

function addGoldenFields(record, radius, occupied, random, addFace) {
  const angle = -.31 + random() * .62;
  const {center} = record;
  function point(u, v, lift) {
    const x = center.x + radius * (u * Math.cos(angle) - v * Math.sin(angle));
    const z = center.z + radius * (u * Math.sin(angle) + v * Math.cos(angle));
    return new Vector3(x, terrainHeight(record, x, z) + lift * radius, z);
  }
  const parcels = [[-.56, -.38, .51, .28], [.07, -.38, .48, .27]];
  if (!occupied) parcels.push([-.54, .02, .64, .32], [.19, .035, .37, .255]);
  function band(left, right, front, back, frontLift, backLift, color) {
    const pieces = Math.ceil((right - left) / .12);
    for (let index = 0; index < pieces; index++) {
      const x = left + index / pieces * (right - left);
      const end = left + (index + 1) / pieces * (right - left);
      const [a, b, c, d] = [
        point(x, front, frontLift), point(x, back, backLift),
        point(end, back, backLift), point(end, front, frontLift),
      ];
      addFace(a, b, c, color);
      addFace(a, c, d, color);
    }
  }
  for (const [index, [x, z, width, depth]] of parcels.entries()) {
    band(x, x + width, z, z + depth, .016, .016, FIELD_SOIL);
    for (let row = .025; row < depth - .032; row += .049) {
      const color = (index + Math.floor(row / .049)) % FIELD_CROPS.length;
      band(x + .018, x + width - .019, z + row, z + row + .014, .017, .046, FIELD_SHADE[color]);
      band(x + .018, x + width - .019, z + row + .014, z + row + .043, .046, .017, FIELD_CROPS[color]);
    }
  }
}

function addSettlement(record, radius, village, random, addFace) {
  const ruined = village?.status === "ruined" || record.cell.condition === "ruined";
  const heading = Math.floor(random() * 6) / 6 * TURN;
  const cosine = Math.cos(heading);
  const sine = Math.sin(heading);
  const {center} = record;
  const city = !village && record.cell.feature === "settlement";
  const houses = city
    ? [[-.38,-.21,.60], [-.02,-.28,.72], [.40,-.27,.62], [-.43,.16,.68], [0,.16,.82], [.38,.19,.65], [.02,.48,.45]]
    : village ? [[0, 0, 1], [-.37, .21, .54], [.39, -.14, .58]] : [[0, 0, 1]];

  for (const [index, [dx, dz, size]] of houses.entries()) {
    const halfWidth = size * .205;
    const halfDepth = size * .144;
    const place = (x, z, height) => new Vector3(
      center.x + radius * ((x + dx) * cosine - (z + dz) * sine), height,
      center.z + radius * ((x + dx) * sine + (z + dz) * cosine),
    );
    const corners = (width, depth, height) => [
      place(-width, -depth, height), place(width, -depth, height),
      place(width, depth, height), place(-width, depth, height),
    ];
    const foundation = corners(halfWidth, halfDepth, 0);
    for (const point of foundation) point.y = terrainHeight(record, point.x, point.z) - radius * .028;
    const eaves = Math.max(...foundation.map(({y}) => y)) + radius * size * .32;
    const walls = corners(halfWidth, halfDepth, eaves);
    if (ruined) {
      for (const point of walls) point.y -= radius * size * (.085 + random() * .16);
      addBelt(foundation, walls, RUIN, addFace);
      continue;
    }
    addBelt(foundation, walls, WALL, addFace);
    const ridge = eaves + radius * size * .25;
    addFace(walls[0], walls[3], place(-halfWidth, 0, ridge), WALL);
    addFace(walls[2], walls[1], place(halfWidth, 0, ridge), WALL);
    const [a, b, c, d] = corners(halfWidth * 1.14, halfDepth * 1.19, eaves - radius * size * .031);
    const left = place(-halfWidth * 1.14, 0, ridge);
    const right = place(halfWidth * 1.14, 0, ridge);
    const palette = city ? CITY_ROOF : ROOF;
    const roof = palette[index % palette.length];
    addFace(a, left, right, roof);
    addFace(a, right, b, roof);
    addFace(d, c, right, roof);
    addFace(d, right, left, roof);
  }
}

function addPalms(record, shore, radius, addFace) {
  const {center, corners} = record;
  const a = corners[shore.first].point;
  const b = corners[shore.second].point;
  for (const t of [.28, .73]) {
    const {x,z} = a.clone().lerp(b, t).lerp(center, .25);
    const y = terrainHeight(record, x, z);
    const tip = new Vector3(x + radius * .046, y + radius * (.39 + t * .15), z);
    const root = crownRing(x, y - radius * .025, z, radius * .025, 4, 0);
    const crown = crownRing(tip.x, tip.y, tip.z, radius * .016, 4, 0);
    addBelt(root, crown, WOOD, addFace);
    for (let i = 0; i < 6; i++) {
      const angle = i * TURN / 6 + t;
      const dx = Math.cos(angle) * radius;
      const dz = Math.sin(angle) * radius;
      const left = new Vector3(tip.x + .12 * dx + .06 * dz, tip.y + .035 * radius, tip.z + .12 * dz - .06 * dx);
      const right = new Vector3(tip.x + .12 * dx - .06 * dz, tip.y + .035 * radius, tip.z + .12 * dz + .06 * dx);
      const leaf = new Vector3(tip.x + .25 * dx, tip.y - .07 * radius, tip.z + .25 * dz);
      addFace(tip, left, right, PALM);
      addFace(left, leaf, right, PALM);
    }
  }
}

function createObjects(records, radius, villages, shores) {
  // One colored mesh covers all the objects. Keeping one owner per face makes every object selectable.
  const settlements = new Map(villages.map((village) => [village.cell, village]));
  const shoresByKey = new Map();
  for (const shore of shores) {
    if (!shoresByKey.has(shore.key)) shoresByKey.set(shore.key, []);
    shoresByKey.get(shore.key).push(shore);
  }
  const positions = [];
  const colors = [];
  const owners = [];
  const forward = new Vector3();
  const backward = new Vector3();
  let owner;
  const addFace = (a, b, c, color) => {
    const light = forward.subVectors(b, a).cross(backward.subVectors(c, a)).normalize().dot(SUN);
    const shade = .49 + Math.max(0, light) * .67;
    for (const {x, y, z} of [a, b, c]) {
      positions.push(x, y, z);
      colors.push(color.r * shade, color.g * shade, color.b * shade);
    }
    owners.push(owner);
  };
  for (const record of records) {
    if (record.isWater) continue;
    const {cell} = record;
    const village = settlements.get(record.key);
    const built = village || cell.feature === "settlement" || (cell.building && cell.building !== "none");
    const trees = TREES[cell.biome];
    const jungle = cell.biome === "jungle";
    const goldenFields = cell.biome === "farmland";
    const banks = shoresByKey.get(record.key);
    if (!built && !trees && !banks && !jungle && !goldenFields) continue;
    owner = record.index;
    const random = cellRandom(cell.q, cell.r, 0xc85c37);
    if (built) addSettlement(record, radius, village, random, addFace);
    if (trees) addTrees(record, radius, trees, built ? 2 : trees.count, random, addFace);
    if (jungle) addJungle(record, radius, built, random, addFace);
    if (goldenFields) addGoldenFields(record, radius, built, random, addFace);
    for (const shore of banks || []) addPalms(record, shore, radius, addFace);
  }
  return {mesh: coloredMesh(positions, colors), owners};
}

function createFalls(sites, byKey, radius) {
  const positions = [];
  const colors = [];
  const faces = [];
  const deep = new Color("#287487");
  const water = new Color("#6fb9c9");
  const crest = new Color("#a9dce4");
  const foam = new Color("#e2f0e6");
  const rock = ["#4c5759", "#65716d", "#8d9180"].map((color) => new Color(color));
  function vertex(point, color) {
    const index = positions.length / 3;
    positions.push(point.x, point.y, point.z);
    colors.push(color.r, color.g, color.b);
    return index;
  }
  function quad(a, b, c, d, first, last = first) {
    const indices = [vertex(a, first), vertex(b, first), vertex(c, last), vertex(d, last)];
    faces.push(indices[0], indices[1], indices[2], indices[0], indices[2], indices[3]);
  }

  for (const {key, neighborKey, first, second, fromNeighbor} of sites) {
    const record = byKey.get(key);
    const neighbor = byKey.get(neighborKey);
    const a = record.corners[first].point;
    const b = record.corners[second].point;
    const edge = a.clone().lerp(b, .5);
    const upstream = fromNeighbor ? neighbor : record;
    const downstream = fromNeighbor ? record : neighbor;
    const start = fromNeighbor ? -.48 : -.67;
    const lip = fromNeighbor ? 0 : -.41;
    const arc = lip + .083;
    const foot = fromNeighbor ? .43 : .065;
    const spill = foot + .26;
    function ground(t, offset, lift = 0) {
      const tile = offset < 0 ? upstream : downstream;
      const p = a.clone().lerp(b, t).addScaledVector(tile.center.clone().sub(edge), Math.abs(offset));
      p.y = terrainHeight(tile, p.x, p.z) + lift * radius;
      return p;
    }
    const sections = [
      [start, .065, deep], [(start + lip) / 2, .17, water], [lip, .235, crest], [arc, .23, water],
      [(arc + foot) / 2, .25, water], [foot, .31, crest], [foot + .085, .34, water], [spill, .08, deep],
    ];
    function flow(t, section, extra = 0) {
      const [offset, width] = sections[section];
      const across = .5 + t * width * (1 + .06 * Math.sin(t * 11 + section * 1.8));
      const p = ground(across, offset, .036 + extra);
      if (section === 3 || section === 4) {
        const progress = section === 3 ? .11 : .48;
        const high = ground(across, lip).y;
        const low = ground(across, foot).y;
        p.y = Math.max(p.y, high + (low - high) * progress + radius * (.04 + extra));
      }
      return p;
    }

    // Break the ledge into stone layers that flank the water and run down to the bank.
    for (const side of [-1, 1]) {
      for (let index = 2; index < 5; index++) {
        const offset = sections[index][0];
        const nextOffset = sections[index + 1][0];
        const outer = .5 + side * (.43 - (index - 2) * .026);
        const taper = .5 + side * (.42 - (index - 2) * .038);
        quad(
          flow(side, index, -.008), ground(outer, offset, .027),
          ground(taper, nextOffset, .018), flow(side, index + 1, -.008),
          rock[index - 2],
        );
      }
    }

    for (let section = 0; section < sections.length - 1; section++) {
      for (let lane = 0; lane < 10; lane++) {
        const left = lane / 5 - 1;
        const right = left + .2;
        quad(
          flow(left, section), flow(right, section), flow(right, section + 1), flow(left, section + 1),
          lane === 0 || lane === 9 ? deep : sections[section][2],
          lane === 0 || lane === 9 ? deep : sections[section + 1][2],
        );
      }
    }
    for (const [t, from, to, width] of [
      [-.78, 3, 5, .087], [-.47, 2, 4, .058], [-.22, 3, 5, .083],
      [.11, 2, 5, .093], [.43, 3, 5, .049], [.69, 2, 4, .067],
    ]) {
      for (let section = from; section < to; section++) {
        quad(
          flow(t, section, .012), flow(t + width, section, .012),
          flow(t + width * .82, section + 1, .012), flow(t, section + 1, .012),
          section === 2 ? crest : foam, section === 3 ? crest : foam,
        );
      }
    }

    // Flecks above the plunge pool keep the foamy landing readable at an oblique angle.
    for (const [t, offset, width] of [[.25, .04, .055], [.66, .05, .07], [.40, .09, .11],
      [.73, .13, .045], [.32, .15, .06], [.52, .18, .07], [.61, .095, .046]]) {
      const center = ground(t, foot + offset, .055);
      const rim = Array.from({length: 7}, (_, index) => {
        const angle = TURN * index / 7;
        return ground(t + Math.cos(angle) * width, foot + offset + Math.sin(angle) * .022, .054);
      });
      for (let index = 0; index < rim.length; index++) {
        faces.push(vertex(center, foam), vertex(rim[index], foam), vertex(rim[(index + 1) % rim.length], crest));
      }
    }
  }
  return coloredMesh(positions, colors, faces);
}

const BAND_TRIANGLES = [0, 3, 1, 1, 3, 4, 1, 4, 2, 2, 4, 5];

function edgeBand(record, first, second, radius, outer, inner) {
  const a = record.corners[first].point;
  const b = record.corners[second].point;
  const innerA = record.inner[first].point;
  const innerB = record.inner[second].point;
  const {center} = record;
  const insetA = 1 - Math.hypot(innerA.x - center.x, innerA.z - center.z) / radius;
  const insetB = 1 - Math.hypot(innerB.x - center.x, innerB.z - center.z) / radius;
  // The middle point follows the diagonal between the two terrain faces along this edge.
  const crossSection = (inset) => [
    a.clone().lerp(innerA, inset / insetA),
    b.clone().lerp(innerA, inset / insetA),
    b.clone().lerp(innerB, inset / insetB),
  ];
  return [...crossSection(outer), ...crossSection(inner)];
}

function createRivers(data, byKey) {
  const {cells, hex: {radius}} = data;
  const positions = [];
  const colors = [];
  const indices = [];
  const bands = RIVER_BANDS.map((band) => ({...band, color: new Color(band.color)}));
  const side = (record, first, second, width) => {
    for (const band of bands) {
      const inset = RIVER_HALF_WIDTH[width] * band.width / (Math.sqrt(3) / 2);
      const start = positions.length / 3;
      for (const point of edgeBand(record, first, second, radius, 0, inset)) {
        positions.push(point.x, point.y + radius * band.lift, point.z);
        colors.push(band.color.r, band.color.g, band.color.b);
      }
      for (const index of BAND_TRIANGLES) indices.push(start + index);
    }
  };
  for (const {key, first, second, width} of riverEdgeSegments(cells)) {
    const record = byKey.get(key);
    side(record, first, second, width);
    const edge = EDGE_CORNERS.findIndex(([a, b]) => a === first && b === second);
    const neighbor = record.neighbors[edge];
    if (neighbor) {
      const [a, b] = EDGE_CORNERS[(edge + 3) % EDGE_CORNERS.length];
      side(neighbor, a, b, width);
    }
  }
  return coloredMesh(positions, colors, indices);
}

function createSelection(radius) {
  const vertexCount = SELECTION_BANDS.length * EDGE_CORNERS.length * 6;
  const positions = new BufferAttribute(new Float32Array(vertexCount * 3), 3).setUsage(DynamicDrawUsage);
  const colors = new Float32Array(vertexCount * 3);
  const indices = [];
  let index = 0;
  for (const [, , style] of SELECTION_BANDS) {
    const color = new Color(style);
    for (let edge = 0; edge < EDGE_CORNERS.length; edge++) {
      for (const vertex of BAND_TRIANGLES) indices.push(index + vertex);
      for (let vertex = 0; vertex < 6; vertex++) color.toArray(colors, (index + vertex) * 3);
      index += 6;
    }
  }
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", positions);
  geometry.setAttribute("color", new BufferAttribute(colors, 3));
  geometry.setIndex(indices);
  const mesh = new Mesh(geometry, new MeshBasicMaterial({vertexColors: true, side: DoubleSide}));
  mesh.frustumCulled = false;
  mesh.visible = false;
  const lift = radius * .024;
  const set = (record, scale) => {
    mesh.visible = Boolean(record);
    if (!record) return;
    const inset = Math.min(.37, 5 / (radius * Math.sqrt(3) / 2 * scale));
    let offset = 0;
    for (const [outer, inner] of SELECTION_BANDS) {
      for (const [i, j] of EDGE_CORNERS) {
        for (const point of edgeBand(record, i, j, radius, inset * outer, inset * inner)) {
          positions.setXYZ(offset++, point.x, point.y + lift, point.z);
        }
      }
    }
    positions.needsUpdate = true;
  };
  return {mesh, set};
}

function createBuildingModels(buildings, byKey, radius, villages) {
  const positions = [];
  const colors = [];
  const owners = [];
  const anchors = new Map();
  const first = new Vector3();
  const second = new Vector3();
  for (const building of buildings) {
    const record = byKey.get(building.cell);
    if (!record || record.isWater || !hasBuildingModel(building.typeCode)) continue;
    const offset = villages.has(record.key) ? .45 * radius : 0;
    const anchor = addBuildingModel(
      building.typeCode, record.center.x + offset, record.center.z + offset * .25, radius * (offset ? .68 : 1),
      (x, z) => terrainHeight(record, x, z),
      (a, b, c, color) => {
        const light = first.subVectors(b, a).cross(second.subVectors(c, a)).normalize().dot(SUN);
        const shade = .66 + Math.max(0, light) * .40;
        for (const {x, y, z} of [a, b, c]) {
          positions.push(x, y, z);
          colors.push(color.r * shade, color.g * shade, color.b * shade);
        }
        owners.push(record.index);
      },
    );
    anchors.set(building, anchor);
  }
  return {mesh: positions.length ? coloredMesh(positions, colors) : null, owners, anchors};
}

export function createWorldMap3D(canvas, data, onFailure, getSurface) {
  const context = canvas.getContext("webgl2", {alpha: false, antialias: true, powerPreference: "low-power"});
  if (!context || context.isContextLost()) throw new Error("WebGL 2 недоступен");

  const scene = new Scene();
  scene.background = new Color("#233743");
  const textures = new Map();
  let renderer;
  let disposed = false;
  let failed = false;
  const signalLoss = () => {
    if (disposed || failed) return;
    failed = true;
    onFailure(new Error("Контекст WebGL потерян"));
  };
  const onContextLost = (event) => {
    event.preventDefault();
    signalLoss();
  };
  const dispose = () => {
    if (disposed) return;
    disposed = true;
    canvas.removeEventListener("webglcontextlost", onContextLost);
    scene.traverse(({geometry, material}) => {
      geometry?.dispose();
      material?.dispose();
    });
    for (const texture of textures.values()) texture?.dispose();
    textures.clear();
    renderer?.dispose();
    scene.clear();
  };

  try {
    renderer = new WebGLRenderer({canvas, context, alpha: false});
    renderer.debug.onShaderError = () => { throw new Error("Ошибка отрисовки WebGL"); };
    canvas.addEventListener("webglcontextlost", onContextLost);
    const falls = waterfallSites(data.cells);
    const {records, byKey} = buildSurface(data, falls);
    const radius = data.hex.radius;
    const terrain = createTerrain(records, data.territories);
    const {grid, coasts, borders, rim, rimOwners} = createMapLines(records, radius);
    const objects = createObjects(records, radius, data.villages || [], oasisShores(data.cells));
    const selection = createSelection(radius);
    scene.add(terrain.mesh, rim, objects.mesh, createRivers(data, byKey), createFalls(falls, byKey, radius),
      grid, coasts, borders, selection.mesh);

    const bounds = mapBounds(data.hex, data.cells);
    const middle = records.length
      ? {x: (bounds.minX + bounds.maxX) / 2, y: (bounds.minY + bounds.maxY) / 2}
      : data.hex.origin;
    const diameter = records.length ? Math.hypot(bounds.maxX - bounds.minX, bounds.maxY - bounds.minY) : 0;
    const span = diameter + radius * 4;
    const camera = new OrthographicCamera();
    const raycaster = new Raycaster();
    const pickable = [terrain.mesh, objects.mesh, rim];
    const owners = new Map([[objects.mesh, objects.owners], [rim, rimOwners]]);
    const pointer = new Vector2();
    const projected = new Vector3();
    let view = null;
    let ratio = 0;
    let layer = null;
    const villages = new Set((data.villages ?? []).map(({cell}) => cell));
    let activeBuildings = null;
    let overlay = null;

    const setBuildings = (buildings) => {
      if (buildings === activeBuildings) return;
      if (overlay?.mesh) {
        scene.remove(overlay.mesh);
        owners.delete(overlay.mesh);
        pickable.pop();
        overlay.mesh.geometry.dispose();
        overlay.mesh.material.dispose();
      }
      overlay = createBuildingModels(buildings, byKey, radius, villages);
      if (overlay.mesh) {
        scene.add(overlay.mesh);
        pickable.push(overlay.mesh);
        owners.set(overlay.mesh, overlay.owners);
      }
      activeBuildings = buildings;
    };

    const setLayer = (nextLayer) => {
      if (!textures.has(nextLayer)) {
        const surface = getSurface?.(nextLayer, Math.min(4096, renderer.capabilities.maxTextureSize));
        const texture = surface ? new CanvasTexture(surface.image) : null;
        if (texture) {
          const {left, top, width, height} = surface;
          texture.colorSpace = SRGBColorSpace;
          texture.repeat.set(1 / width, 1 / height);
          texture.offset.set(-left / width, 1 + top / height);
          texture.anisotropy = Math.min(12, renderer.capabilities.getMaxAnisotropy());
        }
        textures.set(nextLayer, texture);
      }

      const texture = textures.get(nextLayer);
      const {material} = terrain.mesh;
      if (Boolean(texture) !== Boolean(material.map)) material.needsUpdate = true;
      material.map = texture;
      const {array} = terrain.colors;
      if (texture) {
        terrain.shade.forEach((shade, index) => {
          const i = index * 3;
          array.fill(shadeFactor(shade, nextLayer), i, i + 3);
        });
      } else {
        array.set(terrain.palettes[nextLayer]);
      }
      terrain.colors.needsUpdate = true;
      layer = nextLayer;
    };

    const draw = (next) => {
      if (disposed || failed || next.width < 1 || next.height < 1) return;
      if (context.isContextLost()) {
        signalLoss();
        return;
      }
      const dpr = Math.min(Math.max(1.25, next.dpr), 2.5, Math.sqrt(6_500_000 / (next.width * next.height)));
      if (next.width !== view?.width || next.height !== view?.height || dpr !== ratio) {
        renderer.setDrawingBufferSize(next.width, next.height, dpr);
        ratio = dpr;
      }
      if (next.layer !== layer) setLayer(next.layer);
      if (next.selectedKey !== view?.selectedKey || next.scale !== view?.scale) {
        selection.set(byKey.get(next.selectedKey), next.scale);
      }
      grid.visible = next.grid;
      borders.visible = next.layer === "countries";

      const yaw = next.yaw ?? 0;
      const pitch = next.pitch ?? DEFAULT_CAMERA_PITCH;
      const distance = span + Math.hypot(next.centerX - middle.x, next.centerY - middle.y);
      const run = distance * Math.cos(pitch);
      camera.near = .1;
      camera.far = 2 * distance;
      camera.left = -next.width / (2 * next.scale);
      camera.right = -camera.left;
      camera.top = next.height / (2 * next.scale);
      camera.bottom = -camera.top;
      camera.position.set(next.centerX + run * Math.sin(yaw), distance * Math.sin(pitch), next.centerY + run * Math.cos(yaw));
      camera.lookAt(next.centerX, 0, next.centerY);
      camera.updateMatrixWorld();
      camera.updateProjectionMatrix();
      renderer.render(scene, camera);
      view = next;
    };

    const pick = (x, y) => {
      if (!view || disposed || failed || x < 0 || y < 0 || x >= view.width || y >= view.height) return null;
      pointer.set(x / view.width * 2 - 1, 1 - y / view.height * 2);
      raycaster.setFromCamera(pointer, camera);
      const hit = raycaster.intersectObjects(pickable, false)[0];
      if (!hit) return null;
      const recordIndex = owners.get(hit.object)?.[hit.faceIndex] ?? Math.floor(hit.faceIndex / FACES.length);
      return records[recordIndex].key;
    };

    const projectPoint = (point) => {
      if (!view || disposed || failed || !point) return null;
      projected.copy(point).project(camera);
      return {x: (projected.x + 1) * view.width / 2, y: (1 - projected.y) * view.height / 2};
    };
    const project = (cell) => projectPoint(byKey.get(cellKey(cell.q, cell.r))?.center);
    const projectBuilding = (building) => {
      const location = projectPoint(overlay?.anchors.get(building));
      return location && {x: location.x, y: location.y - 17};
    };
    return {draw, pick, project, projectBuilding, setBuildings, dispose};
  } catch (error) {
    dispose();
    throw error;
  }
}
