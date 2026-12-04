import {Color, Vector3} from "./three-atlas-0.187.0.min.js";

const colors = Object.fromEntries(Object.entries({
  stone: "#c5b49a", masonry: "#a38d72", tile: "#754b44", iron: "#453e3c",
  plaster: "#dfc49a", blueTile: "#485d70", window: "#8eb2ba",
  lacquer: "#943f38", cedar: "#6d4332", amber: "#e5ad58", cream: "#e6ce9f",
  soil: "#79513b", crop: "#97a747", youngCrop: "#bdbe59",
  rock: "#72697b", darkRock: "#5c5764", darkness: "#27272e", steel: "#68707e",
  lilac: "#bfa9ca", amethyst: "#8773bc", glint: "#d4c2ed",
}).map(([name, value]) => [name, new Color(value)]));

export function hasBuildingModel(type) {
  return Object.hasOwn(models, type);
}

// Coordinates are in fractions of a hex radius. A uniform foundation lets the
// miniature sit level on slopes, with skirts that meet the terrain at each corner.
export function addBuildingModel(type, x, z, radius, terrainHeight, addFace) {
  const model = Object.hasOwn(models, type) ? models[type] : null;
  if (!model) return null;
  const {height, layout} = model;
  const ground = (u, v) => terrainHeight(x - radius * u, z - radius * v);
  const footprint = rectangle(0, 0, .66, .52);
  const floor = Math.max(ground(0, 0), ...footprint.map(([u, v]) => ground(u, v))) + radius * .013;
  const face = (a, b, c, material) => addFace(a, b, c, colors[material]);
  const point = ([u, v], rise) => new Vector3(x - radius * u, floor + radius * rise, z - radius * v);
  const ring = (outline, rise) => outline.map((corner) => point(corner, rise));
  const cap = (vertices, material) => {
    for (let i = 1; i < vertices.length - 1; i++) face(vertices[0], vertices[i + 1], vertices[i], material);
  };
  const sides = (lower, upper, material) => {
    for (let i = 0; i < lower.length; i++) {
      const j = (i + 1) % lower.length;
      face(lower[i], upper[i], lower[j], material);
      face(lower[j], upper[i], upper[j], material);
    }
  };
  const box = (u, v, w, d, low, high, material) => {
    const outline = rectangle(u, v, w, d);
    const upper = ring(outline, high);
    sides(ring(outline, low), upper, material);
    cap(upper, material);
  };
  const roof = (u, v, w, d, low, high, ridge, material, lip = 0) => {
    const eaves = ring(rectangle(u, v, w, d), low + lip + .015);
    const bend = ring(rectangle(u, v, w * .87, d * .64), low + .015);
    const rooftree = [point([u - ridge / 2, v], high), point([u + ridge / 2, v], high)];
    sides(eaves, bend, material);
    face(bend[0], rooftree[0], rooftree[1], material);
    face(bend[0], rooftree[1], bend[1], material);
    face(bend[1], rooftree[1], bend[2], material);
    face(bend[2], rooftree[1], rooftree[0], material);
    face(bend[2], rooftree[0], bend[3], material);
    face(bend[3], rooftree[0], bend[0], material);
    if (!lip) sides(ring(rectangle(u, v, w, d), low - .015), eaves, material);
  };
  const plinth = ring(footprint, 0);
  const base = footprint.map(([u, v]) => new Vector3(x - u * radius, ground(u, v) - .055 * radius, z - v * radius));
  sides(base, plinth, type === "farm" ? "soil" : "masonry");
  cap(plinth, type === "farm" ? "soil" : "stone");
  layout({box, roof, cap, face, point, ring, sides});
  return new Vector3(x, floor + height * radius, z);
}

function rectangle(x, z, width, depth) {
  const w = width / 2;
  const d = depth / 2;
  return [[x - w, z - d], [x + w, z - d], [x + w, z + d], [x - w, z + d]];
}

const models = {
  defensive: {
    height: .55,
    layout({box}) {
      box(0, .02, .44, .36, 0, .19, "masonry");
      box(0, -.174, .18, .032, 0, .22, "stone");
      box(0, -.193, .106, .016, .012, .15, "iron");
      for (const x of [-.20, .20]) {
        box(x, .02, .19, .23, 0, .43, "stone");
        box(x, .02, .21, .25, .405, .453, "masonry");
        for (const dx of [-.073, .073]) {
          for (const z of [-.071, .109]) box(x + dx, z, .063, .056, .45, .55, "stone");
        }
      }
    },
  },
  operational: {
    height: .50,
    layout({box, roof}) {
      box(-.04, .02, .39, .31, 0, .37, "plaster");
      roof(-.04, .02, .46, .40, .37, .50, .32, "blueTile");
      box(.214, .03, .17, .27, 0, .20, "plaster");
      roof(.215, .03, .20, .34, .20, .28, .118, "blueTile");
      for (const x of [-.15, -.025, .103]) box(x, -.137, .078, .019, .19, .275, "window");
      box(-.024, -.152, .10, .044, 0, .13, "iron");
    },
  },
  entertainment: {
    height: .49,
    layout({box, roof}) {
      box(0, 0, .46, .34, 0, .06, "cream");
      for (const x of [-.19, 0, .19]) {
        box(x, -.123, .032, .044, .06, .30, "lacquer");
        box(x, .123, .032, .044, .06, .30, "lacquer");
      }
      box(0, .11, .38, .058, .07, .19, "cedar");
      box(0, 0, .48, .30, .29, .33, "cedar");
      roof(0, 0, .62, .46, .33, .49, .31, "lacquer", .045);
      for (const x of [-.11, .11]) box(x, -.16, .055, .05, .24, .30, "amber");
    },
  },
  farm: {
    height: .29,
    layout({box, roof}) {
      for (const [index, x] of [-.24, -.135, -.03, .075, .18, .27].entries()) {
        const besideShed = index >= 4;
        const depth = besideShed ? .23 : .42;
        const z = besideShed ? .094 : 0;
        box(x, z, .071, depth, 0, .025, "cedar");
        for (let dz = -.43 * depth; dz < depth * .49; dz += .073) {
          box(x, z + dz, .055, .040, .025, .055 + .016 * (index % 2), index % 2 ? "crop" : "youngCrop");
        }
      }
      box(.217, -.13, .177, .175, 0, .16, "plaster");
      roof(.217, -.13, .204, .20, .16, .29, .15, "tile");
    },
  },
  mine: {
    height: .45,
    layout({box, cap, face, point, ring, sides}) {
      const edges = [[-.29, -.09], [-.23, -.214], [.21, -.211], [.27, -.12], [.254, .119], [.12, .225], [-.18, .227]];
      const ridge = [[-.24, -.071], [-.15, -.162], [.13, -.15], [.22, -.076], [.17, .079], [.097, .143], [-.135, .111]];
      const middle = ridge.map((p, index) => point(p, [.24, .33, .28, .38, .28, .34, .43][index]));
      sides(ring(edges, 0), middle, "rock");
      cap(middle, "darkRock");
      // The portal faces the approach, with an inset timber frame and rail bed.
      const arch = [[-.135, .014], [.135, .014], [.135, .165], [.084, .235], [-.074, .235], [-.135, .17]]
        .map(([x, y]) => point([x, -.226], y));
      for (let i = 1; i < arch.length - 1; i++) face(arch[0], arch[i], arch[i + 1], "darkness");
      box(0, -.226, .317, .056, .220, .26, "cedar");
      for (const x of [-.145, .145]) box(x, -.221, .055, .064, 0, .23, "cedar");
      for (const x of [-.066, .066]) box(x, -.201, .016, .10, .007, .021, "steel");
    },
  },
  special: {
    height: .60,
    layout({box, face, point, ring, sides}) {
      box(0, 0, .42, .38, 0, .06, "lilac");
      box(0, 0, .34, .30, .06, .12, "masonry");
      box(0, 0, .24, .22, .12, .20, "lilac");
      for (const x of [-.23, .23]) for (const z of [-.165, .165]) {
        box(x, z, .054, .052, 0, .24, "lilac");
        box(x, z, .070, .067, .224, .288, "amethyst");
      }
      const cross = [[0, -.126], [.126, 0], [0, .126], [-.126, 0]];
      const belt = ring(cross, .374);
      sides(ring(cross.map(([x, z]) => [x * .27, z * .27]), .207), belt, "amethyst");
      const crown = point([0, 0], .60);
      for (let i = 0; i < belt.length; i++) {
        face(belt[i], crown, belt[(i + 1) % belt.length], i === 0 ? "glint" : "amethyst");
      }
    },
  },
};
