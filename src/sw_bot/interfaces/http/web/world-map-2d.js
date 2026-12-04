import {
  DIRECTIONS, EDGE_CORNERS, RIVER_COLORS, RIVER_HALF_WIDTH, cellAtPoint, cellKey,
  countryColor, hexCorners, landColor, mapBounds, mapCenter, mixColor,
  oasisShores, riverEdgeSegments, waterfallSites, waterColor,
} from "./world-map-geometry.js";

const OCEAN = "#233743";
let grainSource;

const GROVE = [[-.25, -.41], [.28, -.37], [-.52, -.06], [.02, -.03], [.53, .09], [-.31, .36], [.28, .45]];
const FOOTHILL_GROVE = [[-.56, .10], [.56, .13], [-.29, .58], [.25, .61]];
const TREE_GLYPHS = {
  forest: {
    size: .17,
    ink: "#3c5133",
    light: "#b6b272",
    crown: new Path2D("M -.13 .86 V .42 C -1.16 .53 -1.17 -.52 -.57 -.55 C -.52 -1.15 .31 -1.22 .58 -.64 C 1.23 -.57 1.04 .35 .14 .44 V .86 Z"),
    lit: new Path2D("M -.86 -.13 Q -.82 -.48 -.47 -.48 Q -.49 -.86 -.05 -.96 Q .27 -.96 .43 -.65 Q .02 -.67 -.37 -.18 Q -.59 .03 -.86 -.13 Z"),
  },
  coniferous: {
    size: .18,
    ink: "#233f36",
    light: "#8ca992",
    crown: new Path2D("M 0 -1.27 L .48 -.40 H .29 L .70 .29 H .46 L .86 .79 H .12 V 1 H -.12 V .79 H -.86 L -.46 .29 H -.70 L -.29 -.40 H -.48 Z"),
    lit: new Path2D("M -.06 -1.06 L -.41 -.43 H -.24 L -.59 .23 H -.36 L -.69 .65 H -.22 Z"),
  },
  jungle: {
    size: .20,
    ink: "#274739",
    light: "#afbf68",
    crown: new Path2D("M -.13 .89 Q -.24 .38 -.06 .03 C -.70 .08 -.83 .35 -1.03 .51 Q -1.13 -.09 -.25 -.22 Q -.66 -.64 -1.10 -.53 Q -.90 -1.01 -.18 -.49 Q -.19 -1.02 .26 -1.12 Q .39 -.78 .15 -.44 Q .67 -.92 1.06 -.56 Q .51 -.57 .31 -.19 Q 1.12 -.31 1.12 .29 Q .75 .01 .24 .08 Q .08 .36 .10 .86 Z"),
    lit: new Path2D("M -.14 -.38 Q -.72 -.82 -1.01 -.57 Q -.61 -.55 -.19 -.23 L -.13 -.22 Z M .08 -.34 Q .16 -.75 .25 -1.00 Q .31 -.66 .17 -.36 Z M .20 -.25 Q .62 -.69 .92 -.56 Q .57 -.49 .29 -.19 Z"),
  },
};
const MARSH = {
  pool: new Path2D("M -.98 .03 Q -.80 -.32 -.10 -.26 Q .50 -.42 .93 -.13 Q 1.22 .11 .61 .29 Q -.42 .50 -.98 .03 Z"),
  waterline: new Path2D("M -.67 .09 Q -.09 .21 .54 .05"),
  reeds: new Path2D("M -.48 .13 Q -.58 -.28 -.77 -.53 M -.47 .14 Q -.42 -.36 -.20 -.63 M .66 .06 Q .72 -.29 .91 -.48"),
};
const MARSH_POOLS = [[-.26, -.32], [.30, .02], [-.25, .40]];

const MOUNTAIN = {
  body: new Path2D("M -.77 .29 L -.55 .07 L -.20 -.68 L .03 -.36 L .20 -.12 L .37 -.40 L .54 -.11 L .77 .31 L .47 .43 L .14 .39 L -.25 .44 Z"),
  light: new Path2D("M -.77 .29 L -.55 .07 L -.20 -.68 L -.13 -.20 L -.30 .10 L -.25 .44 Z"),
  spur: new Path2D("M .02 .36 L .20 -.12 L .37 -.40 L .36 -.05 L .49 .39 L .14 .39 Z"),
  ridge: new Path2D("M -.63 .13 L -.20 -.68 L .03 -.36 L .20 -.12 L .37 -.40 L .54 -.11"),
  snow: new Path2D("M -.35 -.35 L -.20 -.68 L .09 -.28 L -.12 -.22 L -.16 -.37 L -.28 -.31 Z"),
};
const PLATEAU = {
  body: new Path2D("M -.68 -.14 L -.50 -.31 L -.22 -.29 L .22 -.32 L .49 -.29 L .67 -.17 L .68 -.06 L .76 .04 L .71 .24 L .58 .38 L .35 .42 L .22 .37 L -.04 .43 L -.36 .38 L -.49 .41 L -.62 .33 L -.76 .20 L -.71 .07 Z"),
  rim: new Path2D("M -.68 -.14 L -.50 -.31 L -.22 -.29 L .22 -.32 L .49 -.29 L .67 -.17 L .68 -.06 L .48 .02 L .26 .00 L .04 .06 L -.26 .03 L -.42 .07 L -.60 .00 Z"),
  face: new Path2D("M -.68 -.14 L -.60 .00 L -.42 .07 L -.26 .03 L .04 .06 L .26 .00 L .48 .02 L .46 .31 L .58 .38 L .35 .42 L .22 .37 L -.04 .43 L -.36 .38 L -.49 .41 L -.62 .33 L -.76 .20 L -.71 .07 Z"),
  strata: new Path2D("M -.73 .15 L -.57 .23 L -.43 .24 L -.34 .20 L -.14 .23 M -.03 .24 L .22 .20 L .47 .22 L .70 .15 M -.38 .32 L -.04 .37 L .19 .32 M .32 .32 L .46 .31 L .63 .29"),
  fissures: new Path2D("M -.35 .08 L -.38 .16 L -.34 .21 L -.37 .33 M .12 .07 L .15 .16 L .10 .22 L .16 .31 M .53 .06 L .53 .16 L .48 .26"),
  lip: new Path2D("M -.61 -.18 L -.49 -.28 L -.22 -.26 L .21 -.29 L .47 -.26 L .62 -.17 M -.61 -.01 L -.42 .06 L -.26 .02 M -.13 .04 L .04 .05 L .26 -.01 L .48 .01"),
};
const HILLS = {
  back: new Path2D("M -.77 .21 C -.58 .14 -.54 -.25 -.23 -.27 C .08 -.28 .17 .09 .33 .25 Q -.28 .40 -.77 .21 Z"),
  front: new Path2D("M -.43 .38 C -.25 .34 -.11 .22 .01 .10 C .22 -.15 .46 -.03 .59 .15 Q .70 .36 .78 .38 Q .22 .57 -.43 .38 Z"),
  crests: new Path2D("M -.60 .14 C -.48 .04 -.44 -.24 -.23 -.26 Q -.10 -.28 .01 -.15 M -.17 .30 Q -.06 .19 .02 .11 Q .19 -.06 .35 -.02"),
};
const VOLCANO = {
  cone: new Path2D("M -.63 .29 L -.42 .08 L -.21 -.53 H .18 L .39 -.06 L .62 .29 Q .03 .54 -.63 .29 Z"),
  crater: new Path2D("M -.21 -.53 Q .01 -.62 .18 -.53 L .10 -.42 Q -.03 -.37 -.16 -.43 Z"),
  slope: new Path2D("M -.21 -.49 L -.12 -.39 L -.17 -.08 L -.10 .38 L -.63 .29 L -.42 .08 Z"),
};

function randomSequence(seed) {
  return () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 0x100000000;
  };
}

function polygon(path, vertices) {
  path.moveTo(vertices[0].x, vertices[0].y);
  for (const point of vertices.slice(1)) path.lineTo(point.x, point.y);
  path.closePath();
}

function line(path, a, b) {
  path.moveTo(a.x, a.y);
  path.lineTo(b.x, b.y);
}

function stroke(ctx, path, color, width) {
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.stroke(path);
}

function fill(ctx, path, color) {
  ctx.fillStyle = color;
  ctx.fill(path);
}

function ellipse(ctx, x, y, rx, ry, color, angle = 0) {
  ctx.beginPath();
  ctx.ellipse(x, y, rx, ry, angle, 0, Math.PI * 2);
  ctx.fillStyle = color;
  ctx.fill();
}

function paperGrain(ctx) {
  if (grainSource) return ctx.createPattern(grainSource, "repeat");
  const paper = document.createElement("canvas");
  paper.width = paper.height = 192;
  const source = paper.getContext("2d");
  const pixels = source.createImageData(paper.width, paper.height);
  const random = randomSequence(7208895);
  for (let y = 0; y < paper.height; y++) {
    for (let x = 0; x < paper.width; x++) {
      const wave = Math.cos(x * Math.PI / 48 + Math.sin(y * Math.PI / 32)) * Math.sin(y * Math.PI / 24);
      const grit = wave * .34 + random() - .5;
      const offset = (y * paper.width + x) * 4;
      pixels.data[offset] = grit > 0 ? 231 : 37;
      pixels.data[offset + 1] = grit > 0 ? 216 : 37;
      pixels.data[offset + 2] = grit > 0 ? 170 : 44;
      pixels.data[offset + 3] = Math.min(24, Math.abs(grit) * 45);
    }
  }
  source.putImageData(pixels, 0, 0);
  grainSource = paper;
  return ctx.createPattern(paper, "repeat");
}

function paintWater(ctx, radius, random) {
  const ripples = new Path2D();
  for (let i = 0; i < 11; i++) {
    const x = (random() - .5) * radius * 1.9;
    const y = (random() - .5) * radius * 2;
    const length = radius * (.10 + random() * .42);
    ripples.moveTo(x, y);
    ripples.quadraticCurveTo(x + length * .48, y - length * .14, x + length, y - length * .11);
  }
  stroke(ctx, ripples, "rgba(190,218,197,.34)", .62);
}

function paintGrove(ctx, radius, random, glyph, color, hasRelief) {
  const ink = mixColor(color, glyph.ink, .84);
  const light = mixColor(color, glyph.light, .69);
  const positions = hasRelief ? FOOTHILL_GROVE : GROVE;
  for (const [x, y] of positions) {
    const size = radius * (glyph.size + random() * .032) * (hasRelief ? .72 : 1);
    ctx.save();
    ctx.translate(radius * (x + (random() - .5) * .12), radius * (y + (random() - .5) * .12));
    ctx.scale(size, size);
    ctx.rotate((random() - .5) * .28);
    ellipse(ctx, .20, .64, .97, .42, "rgba(32,46,37,.26)", .24);
    fill(ctx, glyph.crown, ink);
    fill(ctx, glyph.lit, light);
    ctx.restore();
  }
}

function paintMarsh(ctx, radius, random, color, materialOnly) {
  const poolColor = mixColor(color, "#365b60", .80);
  const reedColor = mixColor(color, "#374739", .79);
  const glimmer = mixColor(color, "#b5cec1", .63);
  for (const [x, y] of MARSH_POOLS) {
    const size = radius * (.20 + random() * .08);
    ctx.save();
    ctx.translate(radius * (x + (random() - .5) * .14), radius * (y + (random() - .5) * .12));
    ctx.scale(size, size);
    ctx.rotate((random() - .5) * .21);
    fill(ctx, MARSH.pool, poolColor);
    stroke(ctx, MARSH.waterline, glimmer, .13);
    if (!materialOnly) stroke(ctx, MARSH.reeds, reedColor, .145);
    ctx.restore();
  }
}

function paintGround(ctx, radius, random, cell, color) {
  const marks = new Path2D();
  const lights = new Path2D();
  const sandy = cell.biome === "desert";
  const fertile = cell.biome === "farmland";
  const grove = TREE_GLYPHS[cell.biome];
  for (let i = 0; i < (fertile ? 23 : 15); i++) {
    const x = (random() - .5) * radius * 1.92;
    const y = (random() - .5) * radius * 1.92;
    const wide = radius * (sandy ? .13 + random() * .25 : .02 + random() * .09);
    marks.moveTo(x, y);
    if (sandy) marks.quadraticCurveTo(x + wide * .56, y - wide * .48, x + wide, y - wide * .08);
    else marks.lineTo(x + wide * .6, y - wide);
    lights.moveTo(x - wide * .25, y - .8);
    lights.lineTo(x + wide * .3, y - .9);
  }
  stroke(ctx, marks, mixColor(color, sandy ? "#6e543c" : grove?.ink || "#4b553b", sandy ? .31 : .37), sandy ? .67 : .7);
  stroke(ctx, lights, mixColor(color, grove?.light || "#eee0ae", .53), .56);
}

function paintMountains(ctx, color, snow) {
  fill(ctx, MOUNTAIN.body, mixColor(color, "#3b4243", .77));
  fill(ctx, MOUNTAIN.light, mixColor(color, "#e1cda4", .61));
  fill(ctx, MOUNTAIN.spur, mixColor(color, "#cfbc9d", .40));
  if (snow) fill(ctx, MOUNTAIN.snow, "#eee8d8");
  stroke(ctx, MOUNTAIN.ridge, mixColor(color, "#efe0bf", .82), .047);
}

function paintPlateau(ctx, color, _snow, random) {
  ctx.transform(1, (random() - .5) * .13, (random() - .5) * .18, 1, 0, 0);
  fill(ctx, PLATEAU.body, mixColor(color, "#625046", .73));
  fill(ctx, PLATEAU.face, mixColor(color, "#8b6d54", .58));
  fill(ctx, PLATEAU.rim, mixColor(color, "#e3c998", .66));
  stroke(ctx, PLATEAU.fissures, mixColor(color, "#625046", .73), .039);
  stroke(ctx, PLATEAU.strata, mixColor(color, "#e3c599", .58), .050);
  stroke(ctx, PLATEAU.lip, mixColor(color, "#f1dfb1", .69), .050);
}

function paintFoothills(ctx, color) {
  const front = ctx.createLinearGradient(-.03, -.16, .07, .48);
  front.addColorStop(0, mixColor(color, "#e2d19b", .67));
  front.addColorStop(1, mixColor(color, "#5d6241", .62));
  fill(ctx, HILLS.back, mixColor(color, "#71734d", .64));
  fill(ctx, HILLS.front, front);
  stroke(ctx, HILLS.crests, mixColor(color, "#e5d6a5", .72), .058);
}

function paintVolcano(ctx, color) {
  fill(ctx, VOLCANO.cone, mixColor(color, "#443d3c", .81));
  fill(ctx, VOLCANO.slope, mixColor(color, "#ae9074", .57));
  fill(ctx, VOLCANO.crater, "#3e3938");
  stroke(ctx, VOLCANO.crater, "#b58a73", .055);
}

const RELIEF_PAINTERS = {
  mountains: paintMountains, cliffs: paintMountains, plateau: paintPlateau,
  hills: paintFoothills, volcano: paintVolcano,
};

function paintRelief(ctx, radius, random, cell, color, painter) {
  ctx.save();
  ctx.translate((random() - .5) * radius * .08, (random() - .5) * radius * .14);
  ctx.scale(radius * (.92 + random() * .10), radius * (.92 + random() * .13));
  ellipse(ctx, .06, .35, .72, .17, "rgba(53,48,38,.26)", .065);
  painter(ctx, color, cell.biome === "snow" || cell.elevation > 1500, random);
  ctx.restore();
}

function paintBuilding(ctx, radius, condition) {
  // A common footprint marks a structure recorded in the village plan.
  const ruined = condition === "ruined";
  const construction = condition === "construction";
  ctx.scale(radius / 22, radius / 22);
  ctx.fillStyle = "#95866a";
  ctx.fillRect(-15, -13, 31, 29);
  ctx.fillStyle = "#c4ad83";
  ctx.fillRect(-15, -13, 29, 26);
  ctx.fillStyle = "#8a7860";
  ctx.fillRect(-4, 9, 8, 9);
  ctx.fillStyle = "#5c534b";
  ctx.fillRect(-10, -8, 22, 20);
  ctx.fillStyle = ruined ? "#8b7462" : construction ? "#a39070" : "#9b554c";
  ctx.fillRect(-12, -10, 24, 18);
  if (ruined) {
    const tear = new Path2D();
    polygon(tear, [{x: -3, y: -10}, {x: 6, y: -10}, {x: 2, y: -2}, {x: 10, y: 3}, {x: -5, y: 7}]);
    ctx.fillStyle = "#5d5145";
    ctx.fill(tear);
  } else if (!construction) {
    ctx.fillStyle = "#743e3a";
    ctx.fillRect(-12, -10, 24, 8);
    ctx.fillStyle = "#c98a6a";
    ctx.fillRect(-12, -3, 24, 1.2);
  }
  const planks = new Path2D();
  for (let x = -10; x <= 10; x += 3) line(planks, {x, y: -9}, {x, y: 7});
  stroke(ctx, planks, "rgba(49,36,37,.44)", .55);
}

function paintFields(ctx, radius, color) {
  ctx.save();
  ctx.scale(radius, radius);
  ctx.rotate(-.20);
  const parcels = [[-.71, -.34, .63, .27], [.02, -.34, .65, .29], [-.64, .02, .79, .36], [.25, .05, .34, .36]];
  for (const [i, [x, y, w, h]] of parcels.entries()) {
    ctx.fillStyle = "#58684a";
    ctx.fillRect(x - .043, y - .04, w + .086, h + .08);
    ctx.fillStyle = mixColor(color, i % 2 ? "#d99c39" : "#ebc866", .82);
    ctx.fillRect(x, y, w, h);
    const rows = new Path2D();
    for (let row = y + .065; row < y + h - .025; row += .078) line(rows, {x: x + .029, y: row}, {x: x + w - .029, y: row});
    stroke(ctx, rows, i % 2 ? "#875a32" : "#a77540", .026);
  }
  ctx.restore();
}

function paintTown(ctx, radius) {
  ctx.save();
  ctx.scale(radius, radius);
  ctx.rotate(-.13);
  const walls = new Path2D();
  polygon(walls, [{x:-.57,y:-.26}, {x:.39,y:-.40}, {x:.62,y:-.22}, {x:.57,y:.30}, {x:-.39,y:.44}, {x:-.63,y:.23}]);
  fill(ctx, walls, "#b6a78a");
  stroke(ctx, walls, "#544e48", .10);
  stroke(ctx, walls, "#eee0b4", .048);
  const lane = new Path2D();
  line(lane, {x:-.52,y:.06}, {x:.51,y:-.07});
  stroke(ctx, lane, "#e4cfaa", .076);
  for (const [i, [x, y, w]] of [[-.47,-.20,.24], [-.15,-.25,.28], [.23,-.28,.23], [-.42,.16,.23], [-.10,.10,.31], [.28,.05,.18]].entries()) {
    ctx.fillStyle = "#51473e";
    ctx.fillRect(x, y, w, .16);
    ctx.fillStyle = i % 2 ? "#945c4e" : "#6e6265";
    ctx.fillRect(x, y - .037, w, .13);
    ctx.fillStyle = "#b8a195";
    ctx.fillRect(x, y - .016, w, .026);
  }
  ctx.restore();
}

function paintOasis(ctx, radius) {
  const pool = ctx.createRadialGradient(0, 0, radius * .21, 0, 0, radius * .99);
  pool.addColorStop(0, "#287980");
  pool.addColorStop(.66, "#50aba1");
  pool.addColorStop(1, "#bad098");
  ctx.fillStyle = pool;
  ctx.fillRect(-radius, -radius, radius * 2, radius * 2);
  const ripples = new Path2D();
  ripples.ellipse(-radius * .10, radius * .12, radius * .53, radius * .26, -.23, .12, 2.90);
  ripples.ellipse(radius * .13, -radius * .20, radius * .49, radius * .20, -.23, 3.41, 5.92);
  stroke(ctx, ripples, "#b0d8b5", radius * .045);
}

function paintTile(ctx, tile, radius, layer, materialOnly, village) {
  const {cell, center, path, territory} = tile;
  const random = randomSequence(0xab7e25 ^ Math.imul(cell.q, 18430219) ^ Math.imul(cell.r, 176843));
  if (cell.surface === "water") {
    const color = waterColor(cell);
    ctx.fillStyle = mixColor(color, "#a8c4ac", random() * .038);
    ctx.fill(path);
    stroke(ctx, path, ctx.fillStyle, .65);
    ctx.save();
    ctx.clip(path);
    ctx.translate(center.x, center.y);
    if (cell.feature === "oasis") paintOasis(ctx, radius);
    paintWater(ctx, radius, random);
    ctx.restore();
    return;
  }

  const base = layer === "landscape" ? landColor(cell) : countryColor(cell, territory);
  const color = mixColor(base, "#f0ddb4", random() * .068);
  ctx.fillStyle = color;
  ctx.fill(path);
  stroke(ctx, path, color, .65);
  ctx.save();
  ctx.clip(path);
  ctx.translate(center.x, center.y);
  const shade = ctx.createRadialGradient(-radius * .29, -radius * .26, 0, -radius * .19, 0, radius * 1.22);
  shade.addColorStop(0, "rgba(245,227,166,.15)");
  shade.addColorStop(.65, "rgba(70,66,44,0)");
  shade.addColorStop(1, "rgba(59,52,48,.13)");
  ctx.fillStyle = shade;
  ctx.fillRect(-radius, -radius, radius * 2, radius * 2);
  ctx.globalAlpha = layer === "landscape" ? 1 : .50;
  paintGround(ctx, radius, random, cell, color);
  if (cell.biome === "swamp") paintMarsh(ctx, radius, random, color, materialOnly);

  if (!materialOnly) {
    const painter = RELIEF_PAINTERS[cell.relief];
    const glyph = TREE_GLYPHS[cell.biome];
    ctx.globalAlpha = layer === "landscape" ? 1 : .83;
    if (painter) paintRelief(ctx, radius, random, cell, color, painter);
    ctx.globalAlpha = layer === "landscape" ? 1 : .68;
    if (glyph) paintGrove(ctx, radius, random, glyph, color, Boolean(painter));
  }
  if (!materialOnly && cell.feature === "oasis") {
    ellipse(ctx, 0, 0, radius * .22, radius * .12, "#e0ce96", .37);
    ellipse(ctx, 0, -.4, radius * .18, radius * .09, "#578b83", .37);
  }
  ctx.globalAlpha = 1;
  if (!materialOnly && cell.biome === "farmland") paintFields(ctx, radius, color);
  if (!materialOnly && cell.feature === "settlement" && !village) paintTown(ctx, radius);
  if (!materialOnly && cell.building && cell.building !== "none") paintBuilding(ctx, radius, cell.condition);
  ctx.restore();
}

function paintOasisShore(ctx, tile, first, second, radius) {
  const {corners, center} = tile;
  const [a, b] = [corners[first], corners[second]];
  for (const t of [.30, .74]) {
    const x = .76 * (a.x + t * (b.x - a.x)) + .24 * center.x;
    const y = .76 * (a.y + t * (b.y - a.y)) + .24 * center.y;
    ctx.save();
    ctx.translate(x, y);
    ctx.scale(radius, radius);
    ellipse(ctx, .05, .06, .18, .082, "#476f51", .25);
    const stem = new Path2D();
    stem.moveTo(.01, .13);
    stem.quadraticCurveTo(.10, -.04, 0, -.17);
    stroke(ctx, stem, "#77573c", .044);
    const leaves = new Path2D();
    for (let i = 0; i < 5; i++) {
      const angle = i * Math.PI * 2 / 5 + t;
      leaves.moveTo(0, -.17);
      leaves.quadraticCurveTo(.14 * Math.cos(angle) + .05, -.24 + .11 * Math.sin(angle),
        .19 * Math.cos(angle), -.17 + .16 * Math.sin(angle));
    }
    stroke(ctx, leaves, "#224f3b", .059);
    ctx.restore();
  }
}

function paintFalls(ctx, tiles, site, radius) {
  const {key, neighborKey, first, second, fromNeighbor} = site;
  const {corners, center} = tiles.get(key);
  const other = tiles.get(neighborKey).center;
  const [a, b] = [corners[first], corners[second]];
  const dx = (other.x - center.x) * (fromNeighbor ? -1 : 1) / Math.sqrt(3);
  const dy = (other.y - center.y) * (fromNeighbor ? -1 : 1) / Math.sqrt(3);
  const point = (t, offset) => ({x: a.x + (b.x - a.x) * t + dx * offset, y: a.y + (b.y - a.y) * t + dy * offset});
  const curtain = new Path2D();
  polygon(curtain, [point(.21,-.12), point(.76,-.12), point(.87,.23), point(.14,.23)]);
  fill(ctx, curtain, "#5598a8");
  stroke(ctx, curtain, "#294f59", radius * .048);
  const streaks = new Path2D();
  for (const t of [.27,.40,.53,.66,.74]) line(streaks, point(t,-.10), point(t,.18));
  stroke(ctx, streaks, "#d1e9dd", radius * .047);
  const foam = new Path2D();
  for (const t of [.18,.34,.53,.70,.83]) line(foam, point(t,.25), point(t + .07,.29));
  stroke(ctx, foam, "#eef3dc", radius * .066);
}

function mapPaths(tiles, cells) {
  const all = new Path2D();
  const grid = new Path2D();
  const coast = new Path2D();
  const foam = new Path2D();
  const country = new Path2D();
  const rivers = new Map();
  for (const tile of tiles.values()) {
    const {cell, corners, center, path} = tile;
    all.addPath(path);
    for (const [index, [dq, dr]] of DIRECTIONS.entries()) {
      const neighbor = tiles.get(cellKey(cell.q + dq, cell.r + dr));
      const [first, second] = EDGE_CORNERS[index];
      const a = corners[first];
      const b = corners[second];
      if (!neighbor || index < 3) line(grid, a, b);
      if (cell.surface !== "water" && neighbor?.cell.surface === "water") {
        line(coast, a, b);
        const x = (neighbor.center.x - center.x) * .096;
        const y = (neighbor.center.y - center.y) * .096;
        foam.moveTo(a.x + x, a.y + y);
        foam.quadraticCurveTo((a.x + b.x) / 2 + x * .68, (a.y + b.y) / 2 + y * .68, b.x + x, b.y + y);
      }
      if (index < 3 && cell.surface === "land" && neighbor?.cell.surface === "land" &&
          cell.territoryId !== neighbor.cell.territoryId) line(country, a, b);
    }
  }
  for (const {key, first, second, width} of riverEdgeSegments(cells)) {
    const {corners} = tiles.get(key);
    if (!rivers.has(width)) rivers.set(width, new Path2D());
    line(rivers.get(width), corners[first], corners[second]);
  }
  return {all, grid, coast, foam, country, rivers};
}

function paintRivers(ctx, rivers, radius) {
  // Finish each stroke across the entire network before painting the next one.
  // Tributaries then join the main channel without a dark cap across the join.
  for (const [width, path] of rivers) {
    stroke(ctx, path, RIVER_COLORS.bank, radius * (2 * RIVER_HALF_WIDTH[width] + .042));
  }
  for (const [width, path] of rivers) {
    stroke(ctx, path, RIVER_COLORS.water, radius * 2 * RIVER_HALF_WIDTH[width]);
  }
  for (const [width, path] of rivers) {
    stroke(ctx, path, RIVER_COLORS.light, radius * .52 * RIVER_HALF_WIDTH[width]);
  }
}

function countryLabels(tiles, villages) {
  const areas = new Map();
  for (const tile of tiles.values()) {
    if (tile.cell.surface !== "land" || !tile.territory) continue;
    if (!areas.has(tile.territory.id)) areas.set(tile.territory.id, []);
    areas.get(tile.territory.id).push(tile);
  }
  const villageCells = new Set(villages.map(({cell}) => cell));
  return Array.from(areas.values()).filter((area) => area.length > 5).map((area) => {
    const midX = area.reduce((sum, tile) => sum + tile.center.x, 0) / area.length;
    const midY = area.reduce((sum, tile) => sum + tile.center.y, 0) / area.length;
    const candidates = area.filter(({key}) => !villageCells.has(key));
    const tile = candidates.reduce((best, next) => {
      const distance = ({center}) => Math.hypot(center.x - midX, center.y - midY);
      return distance(next) < distance(best) ? next : best;
    });
    return {name: tile.territory.name, ...tile.center};
  });
}

export function createWorldMap2D(canvas, data) {
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("Canvas 2D unavailable");
  const {hex, cells, territories} = data;
  const territoryById = new Map(territories.map((territory) => [territory.id, territory]));
  const tiles = new Map(cells.map((cell) => {
    const key = cellKey(cell.q, cell.r);
    const corners = hexCorners(hex, cell.q, cell.r);
    const path = new Path2D();
    polygon(path, corners);
    return [key, {key, cell, corners, path, territory: territoryById.get(cell.territoryId), center: mapCenter(hex, cell.q, cell.r)}];
  }));
  const edges = mapPaths(tiles, cells);
  const shores = oasisShores(cells);
  const falls = waterfallSites(cells);
  const villageCells = new Set((data.villages || []).map(({cell}) => cell));
  const labels = countryLabels(tiles, data.villages || []);
  const bounds = mapBounds(hex, cells);
  const rasterPad = 10;
  const left = bounds.minX - rasterPad;
  const top = bounds.minY - rasterPad;
  const width = bounds.maxX - bounds.minX + rasterPad * 2;
  const height = bounds.maxY - bounds.minY + rasterPad * 2;
  const rasters = new Map();
  let view;

  function paintSurface(target, layer, materialOnly, visibleTiles, grainScale = 1) {
    for (const tile of visibleTiles) {
      paintTile(target, tile, hex.radius, layer, materialOnly, villageCells.has(tile.key));
    }
    if (materialOnly) return;
    const grain = paperGrain(target);
    grain.setTransform(new DOMMatrix().scaleSelf(grainScale));
    target.fillStyle = grain;
    target.fill(edges.all);
    stroke(target, edges.coast, "rgba(46,69,67,.49)", 5.6);
    stroke(target, edges.coast, "#c0b391", 1.25);
    stroke(target, edges.foam, "rgba(175,202,178,.43)", .85);
    if (layer === "countries") {
      stroke(target, edges.country, "rgba(56,46,44,.84)", 2.25);
      stroke(target, edges.country, "rgba(242,220,173,.65)", .68);
    }
    for (const {key, first, second} of shores) paintOasisShore(target, tiles.get(key), first, second, hex.radius);
  }

  function raster(layer, materialOnly = false, maxSide = 4096) {
    const key = materialOnly ? `${layer}:material` : layer;
    if (rasters.has(key)) return rasters.get(key);
    const budget = materialOnly ? 6_000_000 : 7_000_000;
    const resolution = Math.min(3.5, maxSide / Math.max(width, height), Math.sqrt(budget / (width * height)));
    const image = document.createElement("canvas");
    image.width = Math.ceil(width * resolution);
    image.height = Math.ceil(height * resolution);
    const sheet = image.getContext("2d");
    sheet.setTransform(resolution, 0, 0, resolution, -left * resolution, -top * resolution);
    sheet.lineJoin = sheet.lineCap = "round";

    paintSurface(sheet, layer, materialOnly, tiles.values());
    const atlas = {image, left, top, width: image.width / resolution, height: image.height / resolution, resolution};
    rasters.set(key, atlas);
    return atlas;
  }

  function project(cell) {
    const {x, y} = mapCenter(hex, cell.q, cell.r);
    return {
      x: (x - view.centerX) * view.scale + view.width / 2,
      y: (y - view.centerY) * view.scale + view.height / 2,
    };
  }

  function draw(next) {
    view = next;
    const ratio = Math.min(view.dpr, Math.sqrt(7_500_000 / (view.width * view.height)));
    const bufferWidth = Math.round(view.width * ratio);
    const bufferHeight = Math.round(view.height * ratio);
    if (canvas.width !== bufferWidth || canvas.height !== bufferHeight) {
      canvas.width = bufferWidth;
      canvas.height = bufferHeight;
    }
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.fillStyle = OCEAN;
    ctx.fillRect(0, 0, view.width, view.height);
    const halo = ctx.createRadialGradient(view.width * .5, view.height * .43, 0,
      view.width * .5, view.height * .43, Math.max(view.width, view.height) * .72);
    halo.addColorStop(0, "rgba(66,103,112,.21)");
    halo.addColorStop(1, "rgba(14,29,38,.48)");
    ctx.fillStyle = halo;
    ctx.fillRect(0, 0, view.width, view.height);

    const atlas = raster(view.layer);
    ctx.save();
    ctx.translate(view.width / 2, view.height / 2);
    ctx.scale(view.scale, view.scale);
    ctx.translate(-view.centerX, -view.centerY);
    ctx.lineJoin = ctx.lineCap = "round";
    ctx.imageSmoothingQuality = "high";
    if (view.scale * ratio <= atlas.resolution * 1.2) {
      ctx.drawImage(atlas.image, atlas.left, atlas.top, atlas.width, atlas.height);
    } else {
      // Draw the visible hexes at native resolution instead of magnifying the overview.
      const halfWidth = view.width / (2 * view.scale) + hex.radius * 2;
      const halfHeight = view.height / (2 * view.scale) + hex.radius * 2;
      const visible = [...tiles.values()].filter(({center}) =>
        Math.abs(center.x - view.centerX) <= halfWidth && Math.abs(center.y - view.centerY) <= halfHeight);
      paintSurface(ctx, view.layer, false, visible, Math.min(1, 1 / view.scale));
    }
    if (view.grid) stroke(ctx, edges.grid, "rgba(29,48,53,.68)", .9 / view.scale);
    paintRivers(ctx, edges.rivers, hex.radius);
    for (const site of falls) paintFalls(ctx, tiles, site, hex.radius);
    const selected = tiles.get(view.selectedKey);
    if (selected) {
      ctx.fillStyle = "rgba(255,225,161,.23)";
      ctx.fill(selected.path);
      stroke(ctx, selected.path, "#463c30", 4.5 / view.scale);
      stroke(ctx, selected.path, "#ffe0a1", 2.1 / view.scale);
    }
    ctx.restore();

    if (view.layer === "countries" && view.width > 550) {
      ctx.font = "600 11px system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.lineJoin = "round";
      for (const {x, y, name} of labels) {
        const labelX = (x - view.centerX) * view.scale + view.width / 2;
        const labelY = (y - view.centerY) * view.scale + view.height / 2;
        if (labelX < 40 || labelX > view.width - 40 || labelY < 20 || labelY > view.height - 20) continue;
        ctx.lineWidth = 3.1;
        ctx.strokeStyle = "rgba(39,44,46,.82)";
        ctx.strokeText(name, labelX, labelY);
        ctx.fillStyle = "#fff0d2";
        ctx.fillText(name, labelX, labelY);
      }
    }
  }

  function pick(x, y) {
    const worldX = (x - view.width / 2) / view.scale + view.centerX;
    const worldY = (y - view.height / 2) / view.scale + view.centerY;
    const {q, r} = cellAtPoint(hex, worldX, worldY);
    const key = cellKey(q, r);
    return tiles.has(key) ? key : null;
  }

  return {draw, pick, project, getSurface: (layer = "landscape", maxSide) => raster(layer, true, maxSide)};
}
