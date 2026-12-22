"""The panel in the sidebar of the 3D view and its buttons."""

from __future__ import annotations

import time

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from mathutils import Vector

from . import branch, core, pieces, printing, send, shelf
from .core import S, tr

TAB = "Mesa"


def _short(text, width, scale=1.0):
    """The text cut to what fits in ``width`` pixels of the panel."""
    room = max(6, int(width / (6.6 * scale * bpy.context.preferences.system.ui_scale)))
    text = " ".join(str(text or "").split())
    return text if len(text) <= room else text[:room - 1].rstrip() + "…"


def _lines(layout, text, width, most=4, icon="NONE"):
    """A text in as many lines as it needs."""
    room = max(12, int(width / (6.3 * bpy.context.preferences.system.ui_scale)) - (3 if icon != "NONE" else 0))
    column, line, rows = layout.column(align=True), "", []
    for word in str(text or "").split():
        if line and len(line) + 1 + len(word) > room:
            rows.append(line)
            line = word
        else:
            line = (line + " " + word).strip()
    rows.append(line)
    if len(rows) > most:
        rows = rows[:most]
        rows[-1] = rows[-1][:room - 1] + "…"
    for i, row in enumerate(rows):
        line = column.row()
        line.scale_y = 0.82
        line.label(text=row, icon=icon if i == 0 else ("BLANK1" if icon != "NONE" else "NONE"))


def _said(cls, es, en):
    """Tooltips follow the language of the panel."""
    cls.description = classmethod(lambda _c, _context, _props: tr(es, en))
    return cls


# ---------------------------------------------------------------------------------------------------------------- the shelf
class MESA_OT_bring(bpy.types.Operator):
    bl_idname = "mesa.bring"
    bl_label = "Traer"
    bl_options = {"INTERNAL"}
    key: StringProperty(options={"SKIP_SAVE"})
    onto: BoolProperty(options={"SKIP_SAVE"})

    @classmethod
    def description(cls, _context, props):
        thing = shelf.thing_of(props.key) or {}
        parts = [thing.get("title") or "", thing.get("summary") or "", thing.get("app_name") or ""]
        return "\n".join(p for p in parts if p) or tr("Traer a la escena", "Bring into the scene")

    def execute(self, context):
        thing = shelf.thing_of(self.key)
        if thing is None:
            return {"CANCELLED"}
        active = context.view_layer.objects.active
        pieces.bring(thing, onto=active.name if self.onto and active else "")
        return {"FINISHED"}


class MESA_OT_place(bpy.types.Operator):
    """Take a piece by the hand: a box of its size follows the mouse over what there is, and it stays where it is let go"""
    bl_idname = "mesa.place"
    bl_label = "Colocar"
    bl_options = {"INTERNAL"}
    key: StringProperty(options={"SKIP_SAVE"})

    def invoke(self, context, event):
        self.thing = shelf.thing_of(self.key)
        if self.thing is None or context.area is None or context.area.type != "VIEW_3D":
            return {"CANCELLED"}
        self.spot, self.started, self.size = Vector(context.scene.cursor.location), time.monotonic(), None
        self.uri = self.thing.get("uri")
        if self.uri:
            core.do(self._measure, self.uri)
        self.handle = bpy.types.SpaceView3D.draw_handler_add(self._draw, (), "WINDOW", "POST_VIEW")
        context.window.cursor_modal_set("SCROLL_XY")
        context.workspace.status_text_set(tr("Suelta o pulsa para dejarla, Esc para cancelar", "Let go or click to leave it, Esc to cancel"))
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def _measure(self, uri):
        size = next((b.get("size_mm") for b in pieces._view(uri).get("blocks") or [] if b.get("size_mm")), None)
        if size:
            core.later(setattr, self, "size", [float(v) for v in size])

    def _under(self, context, event):
        from bpy_extras.view3d_utils import region_2d_to_location_3d, region_2d_to_origin_3d, region_2d_to_vector_3d
        region = next((r for r in context.area.regions if r.type == "WINDOW"), None)
        rv3d = context.area.spaces.active.region_3d
        spot = (event.mouse_x - region.x, event.mouse_y - region.y)
        origin, way = region_2d_to_origin_3d(region, rv3d, spot), region_2d_to_vector_3d(region, rv3d, spot)
        hit, at, _n, _i, _o, _m = context.scene.ray_cast(context.evaluated_depsgraph_get(), origin, way)
        if hit:
            return at
        if abs(way.z) > 1e-4 and -origin.z / way.z > 0:          # the floor
            return origin + way * (-origin.z / way.z)
        return region_2d_to_location_3d(region, rv3d, spot, context.scene.cursor.location)

    def _draw(self):
        import gpu
        from gpu_extras.batch import batch_for_shader
        unit = core.mm_per_unit()
        x, y, z = [v / unit / 2 for v in (self.size or (40.0, 40.0, 40.0))]
        c = [self.spot + Vector((sx * x, sy * y, sz * z * 2)) for sx in (-1, 1) for sy in (-1, 1) for sz in (0, 1)]
        pairs = [(0, 1), (0, 2), (0, 4), (1, 3), (1, 5), (2, 3), (2, 6), (3, 7), (4, 5), (4, 6), (5, 7), (6, 7)]
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        batch = batch_for_shader(shader, "LINES", {"pos": [tuple(c[i]) for p in pairs for i in p]})
        gpu.state.blend_set("ALPHA")
        shader.bind()
        shader.uniform_float("color", (0.95, 0.66, 0.2, 0.95))
        batch.draw(shader)
        gpu.state.blend_set("NONE")

    def _end(self, context):
        bpy.types.SpaceView3D.draw_handler_remove(self.handle, "WINDOW")
        context.window.cursor_modal_restore()
        context.workspace.status_text_set(None)
        core.redraw()

    def modal(self, context, event):
        if event.type == "MOUSEMOVE":
            self.spot = self._under(context, event)
            context.area.tag_redraw()
        elif event.type in ("ESC", "RIGHTMOUSE") and event.value == "PRESS":
            self._end(context)
            return {"CANCELLED"}
        elif event.type == "LEFTMOUSE" and (event.value == "PRESS" or (event.value == "RELEASE" and time.monotonic() - self.started > 0.35)):
            self.spot = self._under(context, event)
            self._end(context)
            pieces.bring(self.thing, at=self.spot)
            return {"FINISHED"}
        elif event.type in ("MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"):
            return {"PASS_THROUGH"}
        return {"RUNNING_MODAL"}


_said(MESA_OT_place, "Cogerla con el ratón y dejarla donde quieras, sobre lo que haya", "Take it with the mouse and leave it where you want, on top of what there is")


class MESA_OT_more(bpy.types.Operator):
    bl_idname = "mesa.more"
    bl_label = "Ver más"
    bl_options = {"INTERNAL"}

    def execute(self, _context):
        S.pages += 1
        shelf.ask_things() if shelf.limit() > len(S.things) else shelf.ask_pictures()
        core.redraw()
        return {"FINISHED"}


_said(MESA_OT_more, "Enseñar más", "Show more")


class MESA_OT_refresh(bpy.types.Operator):
    bl_idname = "mesa.refresh"
    bl_label = "Actualizar"
    bl_options = {"INTERNAL"}

    def execute(self, _context):
        shelf._asked.clear()
        shelf.ask_things()
        send.ask_routes()
        return {"FINISHED"}


_said(MESA_OT_refresh, "Volver a preguntar qué hay", "Ask again what there is")


class MESA_OT_open(bpy.types.Operator):
    bl_idname = "mesa.open"
    bl_label = "Abrir"
    bl_options = {"INTERNAL"}
    url: StringProperty(options={"SKIP_SAVE"})
    uri: StringProperty(options={"SKIP_SAVE"})

    def execute(self, _context):
        if self.url:
            core.open_address(self.url)
        elif self.uri:
            core.do(self._find, self.uri)
        return {"FINISHED"}

    @staticmethod
    def _find(uri):
        try:
            status, got = core.hub("GET", "/api/open" + core.q(uri=uri), timeout=40)
        except core.Away:
            core.later(core.say, tr("El Hub no responde", "The Hub does not answer"), "bad")
            return
        url = got.get("url") or (got.get("target") or {}).get("url") if isinstance(got, dict) else ""
        if status == 200 and url:
            core.later(core.open_address, url)
        else:
            core.later(core.say, str((got or {}).get("error") or tr("No se puede abrir", "It cannot be opened")), "bad")


_said(MESA_OT_open, "Abrirla en su app", "Open it in its app")


class MESA_OT_tray_add(bpy.types.Operator):
    bl_idname = "mesa.tray_add"
    bl_label = "A la bandeja"
    bl_options = {"INTERNAL"}

    def execute(self, _context):
        return {"FINISHED"} if send.to_tray() else {"CANCELLED"}


_said(MESA_OT_tray_add, "Dejar lo elegido en la bandeja, a mano en todas las apps", "Leave what is chosen in the tray, at hand in every app")


class MESA_OT_tray_remove(bpy.types.Operator):
    bl_idname = "mesa.tray_remove"
    bl_label = "Quitar de la bandeja"
    bl_options = {"INTERNAL"}
    key: StringProperty(options={"SKIP_SAVE"})

    def execute(self, _context):
        thing = shelf.thing_of(self.key)
        if thing and thing.get("id"):
            S.tray = [t for t in S.tray if t.get("id") != thing["id"]]
            core.do(self._remove, thing["id"])
        return {"FINISHED"}

    @staticmethod
    def _remove(ident):
        try:
            core.hub("POST", "/api/tray/remove", {"id": ident})
        except core.Away:
            pass


_said(MESA_OT_tray_remove, "Quitarla de la bandeja", "Take it out of the tray")


def _thing_menu(layout, context, key):
    thing = shelf.thing_of(key)
    if thing is None:
        return
    layout.operator("mesa.bring", text=tr("Traer al cursor 3D", "Bring to the 3D cursor"), icon="IMPORT").key = key
    layout.operator_context = "INVOKE_DEFAULT"
    layout.operator("mesa.place", text=tr("Colocar con el ratón", "Place with the mouse"), icon="VIEW_PAN").key = key
    active = context.view_layer.objects.active
    if shelf.usable(thing) == "image" and active and active.type == "MESH":
        op = layout.operator("mesa.bring", text=tr("Poner en %s", "Put on %s") % active.name, icon="TEXTURE")
        op.key, op.onto = key, True
    if thing.get("uri"):
        layout.operator("mesa.open", text=tr("Abrir en %s", "Open in %s") % (thing.get("app_name") or thing.get("app") or core.owner(thing["uri"])), icon="URL").uri = thing["uri"]
    if thing.get("id") and thing in S.tray:
        layout.operator("mesa.tray_remove", text=tr("Quitar de la bandeja", "Take out of the tray"), icon="REMOVE").key = key


class MESA_OT_thing(bpy.types.Operator):
    bl_idname = "mesa.thing"
    bl_label = "Más"
    bl_options = {"INTERNAL"}
    key: StringProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        key = self.key
        thing = shelf.thing_of(key) or {}
        context.window_manager.popup_menu(lambda menu, ctx: _thing_menu(menu.layout, ctx, key), title=_short(thing.get("title"), 300))
        return {"FINISHED"}


_said(MESA_OT_thing, "Más cosas que hacer con ella", "More to do with it")


class MESA_OT_paint(bpy.types.Operator):
    bl_idname = "mesa.paint"
    bl_label = "Poner color"
    bl_options = {"REGISTER", "UNDO"}
    material: StringProperty(options={"SKIP_SAVE"})

    @classmethod
    def description(cls, _context, props):
        return props.material + "\n" + tr("En lo elegido, o en las caras elegidas al editar", "On what is chosen, or on the chosen faces while editing")

    def execute(self, context):
        m = bpy.data.materials.get(self.material)
        objects = context.objects_in_mode if context.mode == "EDIT_MESH" else context.selected_objects
        if m is None or not pieces.paint(m, objects):
            core.say(tr("Elige una pieza", "Choose a part"), "bad")
            return {"CANCELLED"}
        return {"FINISHED"}


class Panel:
    bl_space_type, bl_region_type, bl_category = "VIEW_3D", "UI", TAB


class MESA_PT_shelf(Panel, bpy.types.Panel):
    bl_idname = "MESA_PT_shelf"
    bl_label = ""

    def draw_header(self, _context):
        self.layout.label(text=tr("Tus cosas", "Your things"))

    def draw_header_preset(self, _context):
        row = self.layout.row(align=True)
        if S.busy.get("things") is not None:
            row.label(text="", icon="SORTTIME")
        row.prop(_context.window_manager, "mesa_list", text="", icon="LONGDISPLAY", emboss=False)
        row.operator("mesa.refresh", text="", icon="FILE_REFRESH", emboss=False)

    def draw(self, context):
        layout, width = self.layout, context.region.width - 30
        shows = _rows if context.window_manager.mesa_list else _grid
        _note(layout, width)
        if S.online is False:
            _lines(layout, tr("El Hub está apagado. Se ve lo último que hubo%s.", "The Hub is off. This is the last there was%s.") % (
                tr(" y lo que dan las apps en marcha", " and what the running apps give") if S.direct and S.apps else ""), width, icon="UNLINKED")
        wm = context.window_manager
        row = layout.row(align=True)
        row.prop(wm, "mesa_search", text="", icon="VIEWZOOM")
        row.prop(wm, "mesa_kind", text="")
        tray = [t for t in S.tray if shelf.usable(t)]
        if tray:
            layout.label(text=tr("En la bandeja", "In the tray"))
            shows(layout, tray, width)
        shown = S.things[:shelf.limit()]
        if shown:
            if tray:
                layout.label(text=tr("Lo último", "Latest"))
            shows(layout, shown, width)
            if len(S.things) > shelf.limit():
                layout.operator("mesa.more", text=tr("Ver más", "Show more"))
        elif not S.busy.get("things"):
            if S.query:
                layout.label(text=tr("Nada con «%s»", "Nothing with «%s»") % S.query)
            elif S.online is not None:
                layout.label(text=tr("Aún no hay piezas ni imágenes", "No parts or pictures yet"))
        for palette in bpy.data.palettes:
            if palette.get("hoard_materials"):
                _colours(layout, palette, width)


def _name(thing, things):
    title = thing.get("title") or "—"
    if sum(1 for t in things if t.get("title") == title) > 1 and thing.get("app_name"):      # the same name in two apps: say which
        return "%s, %s" % (thing["app_name"], title)
    return title


def _rows(layout, things, width):
    column = layout.column(align=True)
    for thing in things:
        key, row = shelf.key_of(thing), column.row(align=True)
        busy, icon = "bring:" + key in S.busy, shelf.icon(thing)
        row.enabled = not busy
        text = _short(_name(thing, things), width - 60)
        if icon and not busy:
            row.operator("mesa.bring", text=text, icon_value=icon).key = key
        else:
            row.operator("mesa.bring", text=text, icon="SORTTIME" if busy else {"mesh": "MESH_CUBE", "image": "IMAGE_DATA", "style": "COLOR"}.get(shelf.usable(thing), "USER")).key = key
        row.operator("mesa.thing", text="", icon="DOWNARROW_HLT").key = key


def _grid(layout, things, width):
    scale = bpy.context.preferences.system.ui_scale
    columns = max(1, min(6, int(width / (104 * scale))))
    grid = layout.grid_flow(row_major=True, columns=columns, even_columns=True, even_rows=False, align=False)
    for thing in things:
        key, cell = shelf.key_of(thing), grid.column(align=True)
        icon, busy = shelf.icon(thing), "bring:" + key in S.busy
        kind = shelf.usable(thing)
        if icon:
            cell.template_icon(icon_value=icon, scale=max(3.0, width / columns / 21 / scale))
        else:
            blank = cell.row()
            blank.scale_y = max(3.0, width / columns / 21 / scale)
            blank.alignment = "CENTER"
            blank.label(text="", icon={"mesh": "MESH_CUBE", "image": "IMAGE_DATA", "style": "COLOR", "character": "USER"}.get(kind, "QUESTION"))
        row = cell.row(align=True)
        row.enabled = not busy
        here = thing.get("uri") in S.pieces
        row.operator("mesa.bring", text=_short(_name(thing, things), width / columns - 34 * scale, 0.98), icon="SORTTIME" if busy else ("CHECKMARK" if here else "NONE")).key = key
        row.operator("mesa.thing", text="", icon="DOWNARROW_HLT").key = key
    for _ in range(columns - len(things)):                       # one thing alone does not take the whole width
        grid.label(text="")


def _colours(layout, palette, width):
    import json
    layout.label(text=palette.name, icon="COLOR")
    names = json.loads(palette["hoard_materials"])
    row = layout.grid_flow(row_major=True, columns=max(4, int(width / (26 * bpy.context.preferences.system.ui_scale))), even_columns=True, align=True)
    for name in names[:48]:
        m = bpy.data.materials.get(name)
        if m is None:
            continue
        image = m.preview_ensure() if hasattr(m, "preview_ensure") else None
        row.operator("mesa.paint", text="", icon_value=image.icon_id if image else 0, emboss=True).material = name


def _note(layout, width):
    if S.note:
        row = layout.row()
        row.alert = S.note["kind"] == "bad"
        _lines(row, S.note["text"], width - (50 if S.note.get("open") else 0), icon="ERROR" if S.note["kind"] == "bad" else "CHECKMARK")
        if S.note.get("open"):
            row.operator("mesa.open", text="", icon="URL").url = S.note["open"]
    for key, text in list(S.busy.items()):
        if text:
            layout.label(text=_short(text, width - 20), icon="SORTTIME")


# ------------------------------------------------------------------------------------------------- what the scene holds
class MESA_OT_swap(bpy.types.Operator):
    bl_idname = "mesa.swap"
    bl_label = "Cambiar"
    bl_options = {"INTERNAL"}
    uri: StringProperty(options={"SKIP_SAVE"})

    def execute(self, _context):
        return {"FINISHED"} if pieces.newer(self.uri) else {"CANCELLED"}


_said(MESA_OT_swap, "Poner la versión de ahora en su sitio: conserva el lugar, los modificadores y los grupos. La de antes queda guardada",
      "Put the current version in its place: it keeps the position, the modifiers and the groups. The one before stays in the file")


class MESA_OT_swap_back(bpy.types.Operator):
    bl_idname = "mesa.swap_back"
    bl_label = "Volver a la anterior"
    bl_options = {"INTERNAL"}
    uri: StringProperty(options={"SKIP_SAVE"})

    def execute(self, _context):
        return {"FINISHED"} if pieces.go_back(self.uri) else {"CANCELLED"}


_said(MESA_OT_swap_back, "Poner otra vez la superficie que tenía antes del cambio", "Put back the surface it had before the change")


class MESA_OT_back(bpy.types.Operator):
    bl_idname = "mesa.give_back"
    bl_label = "Devolver"
    bl_options = {"INTERNAL"}
    uri: StringProperty(options={"SKIP_SAVE"})
    proposal: BoolProperty(options={"SKIP_SAVE"})

    @classmethod
    def description(cls, _context, props):
        return tr("Dejarla allí como propuesta, con el antes y el después", "Leave it there as a proposal, with the before and the after") if props.proposal else \
            tr("Llevarla como está aquí, con sus modificadores aplicados, como versión nueva. La de allí no se pierde",
               "Take it as it is here, with its modifiers applied, as a new version. The one there is not lost")

    def execute(self, _context):
        return {"FINISHED"} if send.give_back(self.uri, self.proposal) else {"CANCELLED"}


class MESA_OT_pick(bpy.types.Operator):
    bl_idname = "mesa.pick"
    bl_label = "Elegir"
    bl_options = {"REGISTER", "UNDO"}
    uri: StringProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        row = S.pieces.get(self.uri)
        if not row:
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        for o in context.selected_objects:
            o.select_set(False)
        objects = [bpy.data.objects[n] for n in row["objects"] if n in context.view_layer.objects]
        for o in objects:
            o.select_set(True)
        if objects:
            context.view_layer.objects.active = objects[0]
        return {"FINISHED"}


_said(MESA_OT_pick, "Elegirla en la escena", "Choose it in the scene")


class MESA_PT_here(Panel, bpy.types.Panel):
    bl_idname = "MESA_PT_here"
    bl_label = ""

    @classmethod
    def poll(cls, _context):
        return bool(S.pieces)

    def draw_header(self, _context):
        newer = sum(1 for p in S.pieces.values() if p.get("newer"))
        self.layout.label(text=tr("En esta escena", "In this scene") + (tr(", %d con versión nueva", ", %d with a new version") % newer if newer else ""))

    def draw(self, context):
        layout, width = self.layout, context.region.width - 30
        rows = sorted(S.pieces.values(), key=lambda p: (not p.get("newer"), not p["edited"], p["title"].lower()))
        chosen = {o.get("hoard_uri") for o in context.selected_objects}
        for p in rows[:30]:
            column = layout.column(align=True)
            row = column.row(align=True)
            row.operator("mesa.pick", text=_short(p["title"], width - 40), icon="OUTLINER_OB_MESH" if p["type"] != "image" else "OUTLINER_OB_IMAGE", depress=p["uri"] in chosen).uri = p["uri"]
            row.operator("mesa.open", text="", icon="URL").uri = p["uri"]
            busy = "swap:" + p["uri"] in S.busy or "back:" + p["uri"] in S.busy
            if p.get("newer"):
                line = column.row(align=True)
                line.enabled = not busy
                line.label(text=_short(tr("Ha cambiado en %s", "It changed in %s") % p["app_name"], width - 90))
                line.operator("mesa.swap", text=tr("Cambiar", "Change")).uri = p["uri"]
            if p["edited"] and p["type"] not in ("image", "character"):
                line = column.row(align=True)
                line.enabled = not busy
                line.label(text=tr("La has tocado aquí", "You changed it here"))
                back = line.operator("mesa.give_back", text=tr("Devolver", "Return"))
                back.uri, back.proposal = p["uri"], bool(p.get("newer"))
                if not p.get("newer"):
                    other = line.operator("mesa.give_back", text="", icon="GREASEPENCIL")
                    other.uri, other.proposal = p["uri"], True
            if p["previous"]:
                line = column.row(align=True)
                line.operator("mesa.swap_back", text=tr("Volver a la anterior", "Go back to the previous one"), icon="LOOP_BACK").uri = p["uri"]
        if len(rows) > 30:
            layout.label(text=tr("y %d más", "and %d more") % (len(rows) - 30))


# ------------------------------------------------------------------------------------------------------- to other apps
class MESA_OT_take(bpy.types.Operator):
    bl_idname = "mesa.take"
    bl_label = "Llevar"
    bl_options = {"INTERNAL"}
    index: IntProperty(options={"SKIP_SAVE"})
    answer: StringProperty(options={"SKIP_SAVE"})

    @classmethod
    def description(cls, _context, props):
        return core.of(S.routes[props.index]["does"]) if 0 <= props.index < len(S.routes) else ""

    def invoke(self, context, _event):
        if not 0 <= self.index < len(S.routes):
            return {"CANCELLED"}
        if any(a.get("required") for a in S.routes[self.index]["asks"]):
            return context.window_manager.invoke_props_dialog(self, width=340)
        return self.execute(context)

    def draw(self, _context):
        ask = next(a for a in S.routes[self.index]["asks"] if a.get("required"))
        self.layout.prop(self, "answer", text=core.of(ask["label"]))

    def execute(self, _context):
        route = S.routes[self.index]
        ask = next((a for a in route["asks"] if a.get("required")), None)
        return {"FINISHED"} if send.take(route, answers={ask["arg"]: self.answer} if ask and self.answer else None) else {"CANCELLED"}


class MESA_OT_ways(bpy.types.Operator):
    bl_idname = "mesa.ways"
    bl_label = "Más sitios"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        def draw(menu, _context):
            menu.layout.operator_context = "INVOKE_DEFAULT"
            for i, route in enumerate(S.routes):
                menu.layout.operator("mesa.take", text=send.name_of(route)).index = i
        context.window_manager.popup_menu(draw, title=tr("Llevar a", "Take to"))
        return {"FINISHED"}


_said(MESA_OT_ways, "Todos los sitios que reciben una pieza", "Every place that takes a part")


class MESA_PT_take(Panel, bpy.types.Panel):
    bl_idname = "MESA_PT_take"
    bl_label = ""

    @classmethod
    def poll(cls, _context):
        return bool(send.chosen() or S.sent or S.outbox)

    def draw_header(self, _context):
        n = len(send.chosen())
        self.layout.label(text=tr("Llevar a", "Take to") if n < 2 else tr("Llevar %d a", "Take %d to") % n)

    def draw(self, context):
        layout, width = self.layout, context.region.width - 30
        objects = send.chosen()
        if objects:
            unit = core.mm_per_unit()
            if len(objects) == 1:
                layout.label(text=_short(core.millimetres([max(v * unit, 0.001) for v in objects[0].dimensions]), width), icon="ARROW_LEFTRIGHT")
            column = layout.column(align=True)
            column.operator_context = "INVOKE_DEFAULT"
            direct = [i for i, r in enumerate(S.routes) if r["steps"] == 1][:5]
            for i in direct:
                column.operator("mesa.take", text=_short(send.name_of(S.routes[i]), width)).index = i
            row = column.row(align=True)
            row.operator("mesa.tray_add", text=tr("A la bandeja", "To the tray"))
            if len(S.routes) > len(direct):
                row.operator("mesa.ways", text=tr("Más sitios", "More places"))
            if not S.routes and S.online is False:
                layout.label(text=tr("Hace falta el Hub para verlos", "The Hub is needed to see them"))
        if S.outbox:
            layout.label(text=tr("%d esperando al Hub", "%d waiting for the Hub") % S.outbox, icon="SORTTIME")
        for r in S.sent[:3]:
            row = layout.row(align=True)
            row.label(text=_short("%s, %s" % (r["title"], r["app"]), width - 40), icon={"done": "CHECKMARK", "failed": "ERROR"}.get(r["state"], "SORTTIME"))
            if r.get("open"):
                row.operator("mesa.open", text="", icon="URL").url = r["open"]


# ----------------------------------------------------------------------------------------------------------- the print check
class MESA_OT_check(bpy.types.Operator):
    bl_idname = "mesa.check"
    bl_label = "Comprobar"
    bl_options = {"INTERNAL"}

    def execute(self, _context):
        return {"FINISHED"} if printing.start() else {"CANCELLED"}


_said(MESA_OT_check, "Buscar paredes finas, voladizos, agujeros y piezas sueltas en lo elegido y pintarlos encima",
      "Look for thin walls, overhangs, holes and loose bodies in what is chosen and paint them on it")


class MESA_OT_check_clear(bpy.types.Operator):
    bl_idname = "mesa.check_clear"
    bl_label = "Quitar"
    bl_options = {"INTERNAL"}

    def execute(self, _context):
        printing.clear()
        return {"FINISHED"}


_said(MESA_OT_check_clear, "Quitar la comprobación de la vista", "Take the check off the view")


class MESA_OT_check_look(bpy.types.Operator):
    bl_idname = "mesa.check_look"
    bl_label = "Ver"
    bl_options = {"INTERNAL"}
    index: IntProperty(options={"SKIP_SAVE"})
    select: BoolProperty(options={"SKIP_SAVE"})

    @classmethod
    def description(cls, _context, props):
        return tr("Elegir sus caras para arreglarlas", "Select its faces to fix them") if props.select else tr("Ir a verlo", "Go and see it")

    def execute(self, _context):
        if not 0 <= self.index < len(printing.R.rows):
            return {"CANCELLED"}
        printing.look(self.index)
        if self.select and not printing.select_faces(self.index):
            core.say(tr("Un modificador cambia sus caras: aplícalo para elegirlas", "A modifier changes its faces: apply it to select them"), "bad")
        return {"FINISHED"}


class MESA_OT_check_kind(bpy.types.Operator):
    bl_idname = "mesa.check_kind"
    bl_label = "Ver u ocultar"
    bl_options = {"INTERNAL"}
    kind: StringProperty(options={"SKIP_SAVE"})

    def execute(self, _context):
        printing.R.hidden ^= {self.kind}
        core.redraw()
        return {"FINISHED"}


_said(MESA_OT_check_kind, "Enseñar u ocultar los de esta clase", "Show or hide the ones of this kind")


class MESA_OT_fix(bpy.types.Operator):
    bl_idname = "mesa.fix"
    bl_label = "Arreglar"
    bl_options = {"REGISTER", "UNDO"}
    what: EnumProperty(items=[("holes", "Holes", ""), ("loose", "Loose", ""), ("bed", "Bed", "")], options={"SKIP_SAVE"})

    @classmethod
    def description(cls, _context, props):
        return {"holes": tr("Tapar los bordes abiertos", "Close the open borders"), "loose": tr("Borrar los cuerpos sueltos de la lista", "Delete the loose bodies of the list"),
                "bed": tr("Bajar lo elegido hasta que toque la cama", "Lower what is chosen until it rests on the bed")}[props.what]

    def execute(self, context):
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        done = {"holes": printing.close_holes, "loose": printing.remove_loose, "bed": printing.rest}[self.what]()
        if not done:
            core.say(tr("No ha cambiado nada: puede que lo haga un modificador", "Nothing changed: a modifier may be doing it"), "bad")
            return {"CANCELLED"}
        objects = [bpy.data.objects[n] for n in printing.R.objects if n in bpy.data.objects]
        if objects:
            context.view_layer.update()
            printing.start(objects)
        return {"FINISHED"}


class MESA_PT_print(Panel, bpy.types.Panel):
    bl_idname = "MESA_PT_print"
    bl_label = ""

    def draw_header(self, _context):
        self.layout.label(text=tr("Impresión", "Printing"))

    def draw_header_preset(self, context):
        if printing.R.facts:
            row = self.layout.row(align=True)
            row.prop(context.scene, "hoard_paint", text="", icon="OVERLAY", emboss=False)
            row.operator("mesa.check_clear", text="", icon="X", emboss=False)

    def draw(self, context):
        layout, width, scene, R = self.layout, context.region.width - 30, context.scene, printing.R
        row = layout.row(align=True)
        row.prop(scene, "hoard_wall", text=tr("Pared", "Wall"))
        row.prop(scene, "hoard_angle", text=tr("Ángulo", "Angle"))
        line = layout.row(align=True)
        line.enabled = "check" not in S.busy
        line.operator("mesa.check", text=tr("Comprobar", "Check"))
        line.operator("mesa.fix", text=tr("A la cama", "To the bed")).what = "bed"
        if not R.facts:
            return
        facts = R.facts
        column = layout.column(align=True)
        column.scale_y = 0.85
        column.label(text=_short(core.millimetres([max(v, 0.001) for v in facts["size_mm"]]), width))
        column.label(text=tr("%s cm³, %s triángulos", "%s cm³, %s triangles") % (core.number(facts["volume_mm3"] / 1000, 1), format(facts["triangles"], ",").replace(",", "." if core.lang() == "es" else ",")))
        if R.stale:
            layout.label(text=tr("La pieza ha cambiado", "The part has changed"), icon="FILE_REFRESH")
        if not R.rows:
            layout.label(text=tr("Lista para imprimir", "Ready to print"), icon="CHECKMARK")
        for kind in ("hole", "loose", "wall", "overhang"):
            rows = [(i, r) for i, r in enumerate(R.rows) if r["kind"] == kind]
            if not rows:
                continue
            es, en = {"hole": ("Agujeros", "Holes"), "loose": ("Piezas sueltas", "Loose bodies"), "wall": ("Paredes finas", "Thin walls"), "overhang": ("Voladizos", "Overhangs")}[kind]
            head = layout.row(align=True)
            total = facts["totals"][kind]
            head.operator("mesa.check_kind", text="", icon="HIDE_ON" if kind in R.hidden else "HIDE_OFF", emboss=False).kind = kind
            head.label(text="%s, %d" % (tr(es, en), total))
            if kind in ("hole", "loose"):
                head.operator("mesa.fix", text=tr("Tapar", "Close") if kind == "hole" else tr("Borrar", "Delete")).what = "holes" if kind == "hole" else "loose"
            if kind in R.hidden:
                continue
            column = layout.column(align=True)
            for i, r in rows[:8]:
                line = column.row(align=True)
                line.operator("mesa.check_look", text=_short(printing.words(r), width - 26), depress=i == R.chosen).index = i
                if "origin" in r:
                    pick = line.operator("mesa.check_look", text="", icon="RESTRICT_SELECT_OFF")
                    pick.index, pick.select = i, True
            if len(rows) > 8:
                column.label(text=tr("y %d más", "and %d more") % (total - 8))
        if facts["crowded_edges"]:
            _lines(layout, tr("%d aristas con más de dos caras: el laminador puede fallar ahí", "%d edges with more than two faces: the slicer may fail there") % facts["crowded_edges"], width)


# -------------------------------------------------------------------------------------------------------------- Faustus
class MESA_OT_ask(bpy.types.Operator):
    bl_idname = "mesa.ask"
    bl_label = "Pedir"
    bl_options = {"INTERNAL"}
    ident: StringProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        wm = context.window_manager
        if context.mode != "OBJECT" and context.view_layer.objects.active is not None:
            for o in context.objects_in_mode:
                if o.mode == "EDIT":
                    o.update_from_editmode()
        if branch.ask(wm.mesa_ask, self.ident) is None:
            return {"CANCELLED"}
        wm.mesa_ask = ""
        return {"FINISHED"}


_said(MESA_OT_ask, "Trabaja sobre una copia de lo elegido, aparte. Tú sigues, y luego conservas o descartas cada cambio",
      "It works on a copy of what is chosen, apart. You go on, and later keep or discard each change")


class MESA_OT_branch(bpy.types.Operator):
    bl_idname = "mesa.branch"
    bl_label = "Decidir"
    bl_options = {"INTERNAL"}
    ident: StringProperty(options={"SKIP_SAVE"})
    do: StringProperty(options={"SKIP_SAVE"})
    n: IntProperty(default=0, options={"SKIP_SAVE"})

    @classmethod
    def description(cls, _context, props):
        return {"keep": tr("Ponerlo en la escena", "Put it in the scene"), "discard": tr("Dejar la escena como estaba", "Leave the scene as it was"),
                "before": tr("Ver la escena como estaba", "See the scene as it was"), "after": tr("Ver los cambios en su sitio", "See the changes in place"),
                "both": tr("Ver las dos a la vez", "See both at once"), "chat": tr("Abrir la conversación", "Open the conversation")}.get(props.do, "")

    def execute(self, _context):
        if self.do == "keep":
            branch.keep(self.ident, [self.n] if self.n else "all")
        elif self.do == "discard":
            branch.discard(self.ident, [self.n] if self.n else "all")
        elif self.do == "chat":
            found = branch.get(self.ident)
            if found and found.about.get("chat_url"):
                core.open_address(found.about["chat_url"])
        else:
            branch.view(self.ident, self.do)
        return {"FINISHED"}


class MESA_PT_faustus(Panel, bpy.types.Panel):
    bl_idname = "MESA_PT_faustus"
    bl_label = ""

    def draw_header(self, _context):
        self.layout.label(text="Faustus")

    def draw(self, context):
        layout, width, wm = self.layout, context.region.width - 30, context.window_manager
        open_ = branch.shown()
        ready = next((b for b in open_ if b.about.get("state") in ("ready", "empty", "failed")), None)
        row = layout.row(align=True)
        row.prop(wm, "mesa_ask", text="", icon="GREASEPENCIL")
        row.operator("mesa.ask", text=tr("Pedir", "Ask"))
        names = [o.name for o in context.selected_objects]
        layout.label(text=_short(tr("Sobre %s", "About %s") % (names[0] if len(names) == 1 else tr("%d objetos", "%d objects") % len(names)) if names
                                 else tr("Sin nada elegido, hace algo nuevo", "With nothing chosen, it makes something new"), width))
        for b in open_:
            self._branch(layout, b, width, wm, b is ready)

    def _branch(self, layout, b, width, wm, main):
        about = b.about
        layout.separator()
        _lines(layout, about.get("request"), width, most=2)
        state, rows = about.get("state"), [r for r in branch.rows_of(b) if r["status"] == "pending"]
        icon = branch.icon(b)
        if icon and state == "working":                          # once it is done it is seen in its place
            layout.template_icon(icon_value=icon, scale=min(9.0, width / 26 / bpy.context.preferences.system.ui_scale))
        if state == "working":
            row = layout.row(align=True)
            row.label(text=tr("Trabajando", "Working") + (tr(", %d cambios", ", %d changes") % len(rows) if rows else ""), icon="SORTTIME")
            self._button(row, b, "discard", tr("Parar", "Stop"))
            return
        if about.get("error"):
            _lines(layout, about["error"], width, icon="ERROR")
        if state == "ready":
            if about.get("summary"):
                _lines(layout, about["summary"], width)
            now = about.get("view") or "after"
            seg = layout.row(align=True)
            for do, es, en in (("before", "Antes", "Before"), ("after", "Después", "After"), ("both", "Las dos", "Both")):
                op = seg.operator("mesa.branch", text=tr(es, en), depress=now == do)
                op.ident, op.do = b.id, do
            column = layout.column(align=True)
            for r in rows:
                line = column.row(align=True)
                line.label(text=_short(says(r), width - 52))
                self._button(line, b, "keep", "", r["n"], "CHECKMARK")
                self._button(line, b, "discard", "", r["n"], "X")
        elif state == "empty":
            _lines(layout, about.get("summary") or tr("No ha cambiado nada", "Nothing changed"), width)
        row = layout.row(align=True)
        if state == "ready":
            self._button(row, b, "keep", tr("Conservar todo", "Keep all"))
        self._button(row, b, "discard", tr("Descartar todo", "Discard all") if state == "ready" else tr("Cerrar", "Close"))
        if about.get("chat_url"):
            self._button(row, b, "chat", "", icon="URL")
        if wm.mesa_ask.strip():
            layout.operator("mesa.ask", text=tr("Pedirlo sobre este trabajo", "Ask for it on this work")).ident = b.id

    @staticmethod
    def _button(row, b, do, text, n=0, icon="NONE"):
        op = row.operator("mesa.branch", text=text, icon=icon)
        op.ident, op.do, op.n = b.id, do, n


def says(row):
    """One change in a line: what it is and what is different."""
    if row["kind"] == "new":
        return tr("Nuevo: %s", "New: %s") % row["name"]
    if row["kind"] == "removed":
        return tr("Quita %s", "Removes %s") % row["name"]
    words = {"mesh": tr("forma", "shape"), "place": tr("sitio", "place"), "modifiers": tr("modificadores", "modifiers"), "materials": tr("material", "material")}
    fields = [f for f in row["fields"] if not (f == "materials" and "mesh" in row["fields"])]
    return "%s: %s" % (row["of"], ", ".join(words[f] for f in fields))


# -------------------------------------------------------------------------------------------------------------- settings
class MESA_OT_update(bpy.types.Operator):
    bl_idname = "mesa.update"
    bl_label = "Actualizar"
    bl_options = {"INTERNAL"}

    def execute(self, _context):
        from . import update
        update.now()
        return {"FINISHED"}


_said(MESA_OT_update, "Poner la versión nueva sin cerrar Blender", "Put the new version without closing Blender")


class MESA_PT_settings(Panel, bpy.types.Panel):
    bl_idname = "MESA_PT_settings"
    bl_label = ""
    bl_options = {"DEFAULT_CLOSED"}

    def draw_header(self, _context):
        self.layout.label(text=tr("Escala y ajustes", "Scale and settings"))

    def draw(self, context):
        layout, prefs = self.layout, core.prefs()
        unit = core.mm_per_unit()
        layout.label(text=tr("1 unidad = %s mm", "1 unit = %s mm") % core.number(unit, 3))
        layout.row(align=True).prop(context.scene, "hoard_units", expand=True)
        if prefs:
            layout.prop(prefs, "language", text=tr("Idioma", "Language"))
            layout.prop(prefs, "hub_url", text="Hub")
        row = layout.row()
        row.label(text=tr("Versión %s", "Version %s") % core.VERSION)
        if S.latest and S.latest != core.VERSION:
            row.operator("mesa.update", text=tr("Poner la nueva", "Get the new one"))


class MESA_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__
    language: EnumProperty(items=[("AUTO", "Auto", ""), ("es", "Español", ""), ("en", "English", "")], default="AUTO")
    hub_url: StringProperty(default="", description="Address of the Hub. Empty: the one that installed the add-on")

    def draw(self, _context):
        self.layout.prop(self, "language")
        self.layout.prop(self, "hub_url", text="Hub")


# ---------------------------------------------------------------------------------------------------------------- values
_typed = {"at": 0.0}


def _searched(self, _context):
    S.query, S.kind, S.pages = self.mesa_search.strip(), {"ALL": ""}.get(self.mesa_kind, self.mesa_kind), 1
    _typed["at"] = time.monotonic()


def _settle():
    if _typed["at"] and time.monotonic() - _typed["at"] > 0.25 and "things" not in S.busy:
        _typed["at"] = 0.0
        shelf.ask_things()


_kinds_kept = []


def _kinds(_self, _context):
    icons = {"": "GRID", "mesh": "MESH_CUBE", "image": "IMAGE_DATA", "style": "COLOR", "character": "USER"}
    _kinds_kept[:] = [(k or "ALL", tr(*names), "", icons[k], i) for i, (k, names) in enumerate(shelf.KINDS.items())]
    return _kinds_kept


def _rechecked(_self, _context):
    if printing.R.facts:                                         # another limit: the same pieces again
        printing.R.stale, printing.R.moved = True, time.monotonic()


CLASSES = (MESA_Preferences, MESA_OT_bring, MESA_OT_place, MESA_OT_more, MESA_OT_refresh, MESA_OT_open, MESA_OT_tray_add, MESA_OT_tray_remove, MESA_OT_thing,
           MESA_OT_paint, MESA_OT_swap, MESA_OT_swap_back, MESA_OT_back, MESA_OT_pick, MESA_OT_take, MESA_OT_ways, MESA_OT_check, MESA_OT_check_clear, MESA_OT_check_look,
           MESA_OT_check_kind, MESA_OT_fix, MESA_OT_ask, MESA_OT_branch, MESA_OT_update, MESA_PT_shelf, MESA_PT_here, MESA_PT_faustus, MESA_PT_take, MESA_PT_print, MESA_PT_settings)


def begin():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    wm, scene = bpy.types.WindowManager, bpy.types.Scene
    wm.mesa_search = StringProperty(name="", options={"SKIP_SAVE", "TEXTEDIT_UPDATE"}, update=_searched)
    wm.mesa_kind = EnumProperty(name="", items=_kinds, options={"SKIP_SAVE"}, update=_searched)
    wm.mesa_ask = StringProperty(name="", options={"SKIP_SAVE"})
    wm.mesa_list = BoolProperty(name="", default=False, description="Lista o miniaturas / List or pictures", options={"SKIP_SAVE"}, update=lambda _s, _c: shelf.ask_pictures())
    scene.hoard_units = EnumProperty(name="", items=[("AUTO", "Auto", "Work it out from the scene"), ("MM", "1 mm", "One unit, one millimetre"),
                                                     ("M", "1 m", "The units of the scene")], default="AUTO")
    scene.hoard_wall = FloatProperty(name="", default=0.8, min=0.1, max=10.0, step=10, precision=2, description="mm", update=_rechecked)
    scene.hoard_angle = FloatProperty(name="", default=45.0, min=10.0, max=89.0, step=500, precision=0, description="°", update=_rechecked)
    scene.hoard_paint = BoolProperty(name="", default=True, update=lambda _s, _c: core.redraw())
    core.every(0.1, _settle)


def finish():
    wm, scene = bpy.types.WindowManager, bpy.types.Scene
    for owner, names in ((wm, ("mesa_search", "mesa_kind", "mesa_ask", "mesa_list")), (scene, ("hoard_units", "hoard_wall", "hoard_angle", "hoard_paint"))):
        for name in names:
            if hasattr(owner, name):
                delattr(owner, name)
    for cls in reversed(CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass
