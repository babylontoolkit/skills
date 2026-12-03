"""
bt-blender trims and decals: map geometry onto a trim sheet and place mesh decals, headless.

    import hard_surface_trims as trims

    strips = trims.trim_strips([32, 64, 128, 256], texture_pixels=1024, padding_pixels=4)
    trims.map_quad_strip(obj, bevel_faces, strips[0], pixels_per_metre=512, texture_pixels=1024)
    decal = trims.mesh_decal("Decal_Warning", obj, face_index, 0.12, 0.06, offset=0.0015)

A trim sheet is a texture of horizontal strips, each tiling along U only (a bevelled edge, a panel seam,
a bolt row, a rubber seal). Geometry is unwrapped as quad strips whose V spans one strip and whose U runs
along the strip at the kit's texel density, so one material serves a whole kit and texel density stays
constant. A mesh decal is a separate quad floating just above a surface, carrying a cell of a decal atlas
(a label, a vent, a warning stripe), so detail does not cut topology.
"""
import bmesh
import bpy

# A quad strip face has exactly four corners.
QUAD_CORNERS = 4


def trim_strips(heights_pixels: list, texture_pixels: int = 1024, padding_pixels: int = 4) -> list:
    """
    Lays out trim strips from the top of the texture down, with padding between them so mip levels do not
    bleed one strip into the next. Heights in powers of two (16, 32, 64, 128, 256) keep strips aligned to
    texel blocks at every mip level.

    :param heights_pixels: Strip heights in texture pixels, top first.
    :param texture_pixels: Texture height in pixels.
    :param padding_pixels: Gap above and below each strip, pixels.
    :returns: [{"index", "height_pixels", "v_min", "v_max"}] in UV units (V up, so the top strip is near 1).
    :raises ValueError: when the strips do not fit the texture.
    """
    used = sum(heights_pixels) + 2 * padding_pixels * len(heights_pixels)
    if used > texture_pixels:
        raise ValueError(f"strips need {used} px but the texture is {texture_pixels} px")
    strips, top = [], texture_pixels
    for index, height in enumerate(heights_pixels):
        top -= padding_pixels
        strips.append({"index": index, "height_pixels": height,
                       "v_min": (top - height) / texture_pixels, "v_max": top / texture_pixels})
        top -= height + padding_pixels
    return strips


def _shared_edge(first: bmesh.types.BMFace, second: bmesh.types.BMFace):
    """The edge two faces share, or None."""
    return next((edge for edge in first.edges if second in edge.link_faces), None)


def _order_strip(faces: list) -> list:
    """Orders the faces of an open quad strip from one end to the other."""
    region = set(faces)
    neighbours = {face: [other for edge in face.edges for other in edge.link_faces if other in region and other is not face]
                  for face in faces}
    if any(len(adjacent) > 2 for adjacent in neighbours.values()) or any(_turns(face, adjacent) for face, adjacent in neighbours.items()):
        raise ValueError("the faces are wider than one quad: pick a single row (one quad across)")
    start = next((face for face in faces if len(neighbours[face]) == 1), faces[0])
    ordered = [start]
    while len(ordered) < len(faces):
        following = [face for face in neighbours[ordered[-1]] if face not in ordered]
        if not following:
            raise ValueError("the faces are not one connected quad strip")
        ordered.append(following[0])
    return ordered


def _turns(face: bmesh.types.BMFace, adjacent: list) -> bool:
    """True when a quad's two neighbours meet it on edges that share a corner: the row turns, as in a 2 x 2 patch."""
    if len(adjacent) != 2:
        return False
    first, second = (_shared_edge(face, other) for other in adjacent)
    return any(vertex in second.verts for vertex in first.verts)


def _cross_edges(ordered: list) -> list:
    """The edges across the strip, in order: the first face's free end, each shared edge, the last free end."""
    shared = [_shared_edge(first, second) for first, second in zip(ordered, ordered[1:])]
    first_end = next(edge for edge in ordered[0].edges if edge not in shared and not _touches(edge, shared[:1]))
    last_end = next(edge for edge in ordered[-1].edges if edge not in shared and not _touches(edge, shared[-1:]))
    return [first_end] + shared + [last_end]


def _touches(edge, edges: list) -> bool:
    """True when the edge shares a vertex with any edge in the list."""
    return any(vertex in other.verts for other in edges for vertex in edge.verts)


def _side_a_vertices(cross_edges: list) -> list:
    """For each cross edge, the vertex on the strip's first rail (walking rail edges keeps the side)."""
    side = [cross_edges[0].verts[0]]
    for edge in cross_edges[1:]:
        previous = side[-1]
        side.append(next(vertex for vertex in edge.verts
                         if any(other is previous for rail in vertex.link_edges for other in rail.verts)))
    return side


def map_quad_strip(obj: bpy.types.Object, face_indices: list, strip: dict, pixels_per_metre: float,
                   texture_pixels: int = 1024, uv_name=None) -> dict:
    """
    Unwraps an open strip of quads (a bevel row, a panel seam, a rim) onto one trim strip: V spans the
    strip exactly from one rail of the quads to the other, U runs along the strip at the kit's texel
    density (it may pass 1: trims tile along U). This is what Follow Active Quads plus "fit to strip" does
    by hand.

    :param obj: Mesh object.
    :param face_indices: The strip's quads (connected end to end, one quad wide; a single quad is allowed).
    :param strip: One entry of trim_strips.
    :param pixels_per_metre: Texel density along the strip.
    :param texture_pixels: Trim texture width in pixels.
    :param uv_name: UV map to write (created if missing; default the active map or "UVMap").
    :returns: {"faces", "length_m", "u_span"}.
    :raises ValueError: for non-quads or faces that are not one strip.
    """
    mesh = obj.data
    name = uv_name or (mesh.uv_layers.active.name if mesh.uv_layers.active else "UVMap")
    if name not in mesh.uv_layers:
        mesh.uv_layers.new(name=name)
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(mesh)
    edit_mesh.faces.ensure_lookup_table()
    faces = [edit_mesh.faces[index] for index in face_indices]
    if any(len(face.verts) != QUAD_CORNERS for face in faces):
        raise ValueError("map_quad_strip needs quads")
    ordered = _order_strip(faces) if len(faces) > 1 else faces
    cross = _cross_edges(ordered) if len(faces) > 1 else _single_quad_ends(faces[0])
    side_a = _side_a_vertices(cross)
    positions, length = [0.0], 0.0
    for first, second in zip(cross, cross[1:]):
        length += ((first.verts[0].co + first.verts[1].co) / 2 - (second.verts[0].co + second.verts[1].co) / 2).length
        positions.append(length)
    layer = edit_mesh.loops.layers.uv[name]
    u_scale = pixels_per_metre / texture_pixels
    for face_number, face in enumerate(ordered):
        for slot in (face_number, face_number + 1):
            for vertex in cross[slot].verts:
                v = strip["v_max"] if vertex is side_a[slot] else strip["v_min"]
                for loop in face.loops:
                    if loop.vert is vertex:
                        loop[layer].uv = (positions[slot] * u_scale, v)
    edit_mesh.to_mesh(mesh)
    edit_mesh.free()
    return {"faces": len(faces), "length_m": round(length, 6), "u_span": round(length * u_scale, 6)}


def _single_quad_ends(face: bmesh.types.BMFace) -> list:
    """For a lone quad, its two shorter opposite edges (the strip runs along the longer ones)."""
    edges = list(face.edges)
    first_pair, second_pair = (edges[0], edges[2]), (edges[1], edges[3])
    if sum(edge.calc_length() for edge in first_pair) <= sum(edge.calc_length() for edge in second_pair):
        return list(first_pair)
    return list(second_pair)


def mesh_decal(name: str, target: bpy.types.Object, face_index: int, width: float, height: float,
               offset: float = 0.0015, uv_rect: tuple = (0.0, 0.0, 1.0, 1.0), material=None) -> bpy.types.Object:
    """
    A mesh decal: a quad centred on a flat face of the target, lying in its plane and lifted `offset` along
    its normal, with UVs on one cell of a decal atlas. Long side along the face's longest edge. The decal is
    a separate object named so QA can allow it to float (qa-check --allow-floating <name>).

    Lift it just enough that it never z-fights at the far end of the camera range: depth precision falls
    with distance, so a decal seen from 50 m needs more lift than one seen from 2 m. 1-2 mm holds for
    props seen within about 20 m with a 0.1 m near plane; check it in the game camera.

    :param name: Object name.
    :param target: The surface object (world transform applied to the decal).
    :param face_index: A flat face of the target.
    :param width: Decal size along the face's longest edge, metres.
    :param height: Decal size across it, metres.
    :param offset: Lift above the surface, metres.
    :param uv_rect: (u_min, v_min, u_max, v_max) of the atlas cell.
    :param material: Optional decal material (alpha-blended or alpha-tested, no shadow casting).
    :returns: The decal object.
    """
    polygon = target.data.polygons[face_index]
    world = target.matrix_world
    normal = (world.to_3x3() @ polygon.normal).normalized()
    centre = world @ polygon.center + normal * offset
    corners = [world @ target.data.vertices[index].co for index in polygon.vertices]
    longest = max(((corners[i], corners[(i + 1) % len(corners)]) for i in range(len(corners))),
                  key=lambda pair: (pair[1] - pair[0]).length)
    along = (longest[1] - longest[0]).normalized()
    across = normal.cross(along).normalized()
    half_u, half_v = along * (width / 2), across * (height / 2)
    # Counter-clockwise in (along, across), so the face normal is along x across = the surface normal.
    points = [centre - half_u - half_v, centre + half_u - half_v, centre + half_u + half_v, centre - half_u + half_v]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(point) for point in points], [], [(0, 1, 2, 3)])
    u_min, v_min, u_max, v_max = uv_rect
    layer = mesh.uv_layers.new(name="UVMap")
    for loop, uv in zip(mesh.loops, ((u_min, v_min), (u_max, v_min), (u_max, v_max), (u_min, v_max))):
        layer.data[loop.index].uv = uv
    if material is not None:
        mesh.materials.append(material)
    decal = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(decal)
    return decal
