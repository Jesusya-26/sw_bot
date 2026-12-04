const segments = 64;

export function addPodium(viewer, renderer) {
  const {viewerScene, Mesh, BufferGeometry, Float32BufferAttribute, MeshStandardMaterial} = renderer;
  const scene = viewer[viewerScene];
  const center = viewer.getBoundingBoxCenter();
  const {x, y, z} = viewer.getDimensions();
  if (y <= 0) return () => {};

  const radiusX = Math.max(y * 0.23, x * 0.18);
  const radiusZ = Math.max(y * 0.18, z * 0.55);
  const thickness = y * 0.038;
  const positions = [];
  const rim = (index, height, inset) => {
    const angle = index / segments * 2 * Math.PI;
    return [Math.cos(angle) * radiusX * inset, height, Math.sin(angle) * radiusZ * inset];
  };
  for (let index = 0; index < segments; index++) {
    const top = rim(index, 0, 0.96);
    const nextTop = rim(index + 1, 0, 0.96);
    const edge = rim(index, -thickness * 0.23, 1);
    const nextEdge = rim(index + 1, -thickness * 0.23, 1);
    const base = rim(index, -thickness, 1);
    const nextBase = rim(index + 1, -thickness, 1);
    positions.push(
      0, 0, 0, ...nextTop, ...top,
      ...top, ...nextTop, ...edge, ...nextTop, ...nextEdge, ...edge,
      ...edge, ...nextEdge, ...base, ...nextEdge, ...nextBase, ...base,
      0, -thickness, 0, ...base, ...nextBase,
    );
  }
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new Float32BufferAttribute(positions, 3));
  geometry.computeVertexNormals();
  const material = new MeshStandardMaterial({color: 0x555062, roughness: 0.82});
  const podium = new Mesh(geometry, material);
  podium.name = "Character podium";
  podium.position.set(center.x, center.y - y / 2, center.z);
  podium.raycast = () => {};
  scene.target.add(podium);
  scene.queueRender();
  return () => {
    podium.removeFromParent();
    geometry.dispose();
    material.dispose();
  };
}
