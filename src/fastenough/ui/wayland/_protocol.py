"""Wayland protocol interface, message and enum tables.

Generated from ``tools/wayland-protocols/*.xml`` by ``tools/wayland_scanner.py``.
Do not edit by hand; rerun the scanner after changing any protocol XML.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "INTERFACES",
    "Arg",
    "Enum",
    "EnumEntry",
    "Interface",
    "Message",
]


@dataclass(frozen=True, slots=True)
class Arg:
    name: str
    type: str
    interface: str | None = None
    allow_null: bool = False
    enum: str | None = None


@dataclass(frozen=True, slots=True)
class Message:
    name: str
    opcode: int
    args: tuple[Arg, ...]
    since: int = 1
    is_destructor: bool = False
    fd_count: int = 0


@dataclass(frozen=True, slots=True)
class EnumEntry:
    name: str
    value: int
    since: int = 1


@dataclass(frozen=True, slots=True)
class Enum:
    name: str
    entries: tuple[EnumEntry, ...]
    bitfield: bool = False
    since: int = 1

    def __getitem__(self, name: str) -> int:
        for entry in self.entries:
            if entry.name == name:
                return entry.value
        raise KeyError(name)

    def get(self, name: str, default: int | None = None) -> int | None:
        for entry in self.entries:
            if entry.name == name:
                return entry.value
        return default


@dataclass(frozen=True, slots=True)
class Interface:
    name: str
    version: int
    requests: tuple[Message, ...]
    events: tuple[Message, ...]
    enums: dict[str, Enum]

    def request(self, name: str) -> Message:
        for msg in self.requests:
            if msg.name == name:
                return msg
        raise KeyError(f"{self.name} has no request {name!r}")

    def event(self, name: str) -> Message:
        for msg in self.events:
            if msg.name == name:
                return msg
        raise KeyError(f"{self.name} has no event {name!r}")

    def enum(self, name: str) -> Enum:
        return self.enums[name]


INTERFACES: dict[str, Interface] = {
    "wp_cursor_shape_manager_v1": Interface(
        "wp_cursor_shape_manager_v1",
        2,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message(
                "get_pointer",
                1,
                (
                    Arg(
                        "cursor_shape_device",
                        "new_id",
                        interface="wp_cursor_shape_device_v1",
                    ),
                    Arg("pointer", "object", interface="wl_pointer"),
                ),
            ),
            Message(
                "get_tablet_tool_v2",
                2,
                (
                    Arg(
                        "cursor_shape_device",
                        "new_id",
                        interface="wp_cursor_shape_device_v1",
                    ),
                    Arg("tablet_tool", "object", interface="zwp_tablet_tool_v2"),
                ),
            ),
        ),
        events=(),
        enums={},
    ),
    "wp_cursor_shape_device_v1": Interface(
        "wp_cursor_shape_device_v1",
        2,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message(
                "set_shape",
                1,
                (
                    Arg("serial", "uint"),
                    Arg("shape", "uint", enum="shape"),
                ),
            ),
        ),
        events=(),
        enums={
            "shape": Enum(
                "shape",
                (
                    EnumEntry("default", 1),
                    EnumEntry("context_menu", 2),
                    EnumEntry("help", 3),
                    EnumEntry("pointer", 4),
                    EnumEntry("progress", 5),
                    EnumEntry("wait", 6),
                    EnumEntry("cell", 7),
                    EnumEntry("crosshair", 8),
                    EnumEntry("text", 9),
                    EnumEntry("vertical_text", 10),
                    EnumEntry("alias", 11),
                    EnumEntry("copy", 12),
                    EnumEntry("move", 13),
                    EnumEntry("no_drop", 14),
                    EnumEntry("not_allowed", 15),
                    EnumEntry("grab", 16),
                    EnumEntry("grabbing", 17),
                    EnumEntry("e_resize", 18),
                    EnumEntry("n_resize", 19),
                    EnumEntry("ne_resize", 20),
                    EnumEntry("nw_resize", 21),
                    EnumEntry("s_resize", 22),
                    EnumEntry("se_resize", 23),
                    EnumEntry("sw_resize", 24),
                    EnumEntry("w_resize", 25),
                    EnumEntry("ew_resize", 26),
                    EnumEntry("ns_resize", 27),
                    EnumEntry("nesw_resize", 28),
                    EnumEntry("nwse_resize", 29),
                    EnumEntry("col_resize", 30),
                    EnumEntry("row_resize", 31),
                    EnumEntry("all_scroll", 32),
                    EnumEntry("zoom_in", 33),
                    EnumEntry("zoom_out", 34),
                    EnumEntry("dnd_ask", 35, since=2),
                    EnumEntry("all_resize", 36, since=2),
                ),
            ),
            "error": Enum("error", (EnumEntry("invalid_shape", 1),)),
        },
    ),
    "wp_fractional_scale_manager_v1": Interface(
        "wp_fractional_scale_manager_v1",
        1,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message(
                "get_fractional_scale",
                1,
                (
                    Arg("id", "new_id", interface="wp_fractional_scale_v1"),
                    Arg("surface", "object", interface="wl_surface"),
                ),
            ),
        ),
        events=(),
        enums={
            "error": Enum("error", (EnumEntry("fractional_scale_exists", 0),)),
        },
    ),
    "wp_fractional_scale_v1": Interface(
        "wp_fractional_scale_v1",
        1,
        requests=(Message("destroy", 0, (), is_destructor=True),),
        events=(Message("preferred_scale", 0, (Arg("scale", "uint"),)),),
        enums={},
    ),
    "wp_viewporter": Interface(
        "wp_viewporter",
        1,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message(
                "get_viewport",
                1,
                (
                    Arg("id", "new_id", interface="wp_viewport"),
                    Arg("surface", "object", interface="wl_surface"),
                ),
            ),
        ),
        events=(),
        enums={
            "error": Enum("error", (EnumEntry("viewport_exists", 0),)),
        },
    ),
    "wp_viewport": Interface(
        "wp_viewport",
        1,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message(
                "set_source",
                1,
                (
                    Arg("x", "fixed"),
                    Arg("y", "fixed"),
                    Arg("width", "fixed"),
                    Arg("height", "fixed"),
                ),
            ),
            Message(
                "set_destination",
                2,
                (
                    Arg("width", "int"),
                    Arg("height", "int"),
                ),
            ),
        ),
        events=(),
        enums={
            "error": Enum(
                "error",
                (
                    EnumEntry("bad_value", 0),
                    EnumEntry("bad_size", 1),
                    EnumEntry("out_of_buffer", 2),
                    EnumEntry("no_surface", 3),
                ),
            ),
        },
    ),
    "wl_display": Interface(
        "wl_display",
        1,
        requests=(
            Message("sync", 0, (Arg("callback", "new_id", interface="wl_callback"),)),
            Message(
                "get_registry",
                1,
                (Arg("registry", "new_id", interface="wl_registry"),),
            ),
        ),
        events=(
            Message(
                "error",
                0,
                (
                    Arg("object_id", "object"),
                    Arg("code", "uint"),
                    Arg("message", "string"),
                ),
            ),
            Message("delete_id", 1, (Arg("id", "uint"),)),
        ),
        enums={
            "error": Enum(
                "error",
                (
                    EnumEntry("invalid_object", 0),
                    EnumEntry("invalid_method", 1),
                    EnumEntry("no_memory", 2),
                    EnumEntry("implementation", 3),
                ),
            ),
        },
    ),
    "wl_registry": Interface(
        "wl_registry",
        1,
        requests=(
            Message(
                "bind",
                0,
                (
                    Arg("name", "uint"),
                    Arg("id", "new_id"),
                ),
            ),
        ),
        events=(
            Message(
                "global",
                0,
                (
                    Arg("name", "uint"),
                    Arg("interface", "string"),
                    Arg("version", "uint"),
                ),
            ),
            Message("global_remove", 1, (Arg("name", "uint"),)),
        ),
        enums={},
    ),
    "wl_callback": Interface(
        "wl_callback",
        1,
        requests=(),
        events=(
            Message("done", 0, (Arg("callback_data", "uint"),), is_destructor=True),
        ),
        enums={},
    ),
    "wl_compositor": Interface(
        "wl_compositor",
        7,
        requests=(
            Message(
                "create_surface",
                0,
                (Arg("id", "new_id", interface="wl_surface"),),
            ),
            Message("create_region", 1, (Arg("id", "new_id", interface="wl_region"),)),
            Message("release", 2, (), since=7, is_destructor=True),
        ),
        events=(),
        enums={},
    ),
    "wl_shm_pool": Interface(
        "wl_shm_pool",
        3,
        requests=(
            Message(
                "create_buffer",
                0,
                (
                    Arg("id", "new_id", interface="wl_buffer"),
                    Arg("offset", "int"),
                    Arg("width", "int"),
                    Arg("height", "int"),
                    Arg("stride", "int"),
                    Arg("format", "uint", enum="wl_shm.format"),
                ),
            ),
            Message("destroy", 1, (), is_destructor=True),
            Message("resize", 2, (Arg("size", "int"),)),
        ),
        events=(),
        enums={
            "error": Enum(
                "error",
                (
                    EnumEntry("invalid_format", 0),
                    EnumEntry("invalid_stride", 1),
                ),
                since=3,
            ),
        },
    ),
    "wl_shm": Interface(
        "wl_shm",
        3,
        requests=(
            Message(
                "create_pool",
                0,
                (
                    Arg("id", "new_id", interface="wl_shm_pool"),
                    Arg("fd", "fd"),
                    Arg("size", "int"),
                ),
                fd_count=1,
            ),
            Message("release", 1, (), since=2, is_destructor=True),
        ),
        events=(Message("format", 0, (Arg("format", "uint", enum="format"),)),),
        enums={
            "error": Enum(
                "error",
                (
                    EnumEntry("invalid_format", 0),
                    EnumEntry("invalid_stride", 1),
                    EnumEntry("invalid_fd", 2),
                ),
                since=3,
            ),
            "format": Enum(
                "format",
                (
                    EnumEntry("argb8888", 0),
                    EnumEntry("xrgb8888", 1),
                    EnumEntry("c8", 538982467),
                    EnumEntry("rgb332", 943867730),
                    EnumEntry("bgr233", 944916290),
                    EnumEntry("xrgb4444", 842093144),
                    EnumEntry("xbgr4444", 842089048),
                    EnumEntry("rgbx4444", 842094674),
                    EnumEntry("bgrx4444", 842094658),
                    EnumEntry("argb4444", 842093121),
                    EnumEntry("abgr4444", 842089025),
                    EnumEntry("rgba4444", 842088786),
                    EnumEntry("bgra4444", 842088770),
                    EnumEntry("xrgb1555", 892424792),
                    EnumEntry("xbgr1555", 892420696),
                    EnumEntry("rgbx5551", 892426322),
                    EnumEntry("bgrx5551", 892426306),
                    EnumEntry("argb1555", 892424769),
                    EnumEntry("abgr1555", 892420673),
                    EnumEntry("rgba5551", 892420434),
                    EnumEntry("bgra5551", 892420418),
                    EnumEntry("rgb565", 909199186),
                    EnumEntry("bgr565", 909199170),
                    EnumEntry("rgb888", 875710290),
                    EnumEntry("bgr888", 875710274),
                    EnumEntry("xbgr8888", 875709016),
                    EnumEntry("rgbx8888", 875714642),
                    EnumEntry("bgrx8888", 875714626),
                    EnumEntry("abgr8888", 875708993),
                    EnumEntry("rgba8888", 875708754),
                    EnumEntry("bgra8888", 875708738),
                    EnumEntry("xrgb2101010", 808669784),
                    EnumEntry("xbgr2101010", 808665688),
                    EnumEntry("rgbx1010102", 808671314),
                    EnumEntry("bgrx1010102", 808671298),
                    EnumEntry("argb2101010", 808669761),
                    EnumEntry("abgr2101010", 808665665),
                    EnumEntry("rgba1010102", 808665426),
                    EnumEntry("bgra1010102", 808665410),
                    EnumEntry("yuyv", 1448695129),
                    EnumEntry("yvyu", 1431918169),
                    EnumEntry("uyvy", 1498831189),
                    EnumEntry("vyuy", 1498765654),
                    EnumEntry("ayuv", 1448433985),
                    EnumEntry("nv12", 842094158),
                    EnumEntry("nv21", 825382478),
                    EnumEntry("nv16", 909203022),
                    EnumEntry("nv61", 825644622),
                    EnumEntry("yuv410", 961959257),
                    EnumEntry("yvu410", 961893977),
                    EnumEntry("yuv411", 825316697),
                    EnumEntry("yvu411", 825316953),
                    EnumEntry("yuv420", 842093913),
                    EnumEntry("yvu420", 842094169),
                    EnumEntry("yuv422", 909202777),
                    EnumEntry("yvu422", 909203033),
                    EnumEntry("yuv444", 875713881),
                    EnumEntry("yvu444", 875714137),
                    EnumEntry("r8", 538982482),
                    EnumEntry("r16", 540422482),
                    EnumEntry("rg88", 943212370),
                    EnumEntry("gr88", 943215175),
                    EnumEntry("rg1616", 842221394),
                    EnumEntry("gr1616", 842224199),
                    EnumEntry("xrgb16161616f", 1211388504),
                    EnumEntry("xbgr16161616f", 1211384408),
                    EnumEntry("argb16161616f", 1211388481),
                    EnumEntry("abgr16161616f", 1211384385),
                    EnumEntry("xyuv8888", 1448434008),
                    EnumEntry("vuy888", 875713878),
                    EnumEntry("vuy101010", 808670550),
                    EnumEntry("y210", 808530521),
                    EnumEntry("y212", 842084953),
                    EnumEntry("y216", 909193817),
                    EnumEntry("y410", 808531033),
                    EnumEntry("y412", 842085465),
                    EnumEntry("y416", 909194329),
                    EnumEntry("xvyu2101010", 808670808),
                    EnumEntry("xvyu12_16161616", 909334104),
                    EnumEntry("xvyu16161616", 942954072),
                    EnumEntry("y0l0", 810299481),
                    EnumEntry("x0l0", 810299480),
                    EnumEntry("y0l2", 843853913),
                    EnumEntry("x0l2", 843853912),
                    EnumEntry("yuv420_8bit", 942691673),
                    EnumEntry("yuv420_10bit", 808539481),
                    EnumEntry("xrgb8888_a8", 943805016),
                    EnumEntry("xbgr8888_a8", 943800920),
                    EnumEntry("rgbx8888_a8", 943806546),
                    EnumEntry("bgrx8888_a8", 943806530),
                    EnumEntry("rgb888_a8", 943798354),
                    EnumEntry("bgr888_a8", 943798338),
                    EnumEntry("rgb565_a8", 943797586),
                    EnumEntry("bgr565_a8", 943797570),
                    EnumEntry("nv24", 875714126),
                    EnumEntry("nv42", 842290766),
                    EnumEntry("p210", 808530512),
                    EnumEntry("p010", 808530000),
                    EnumEntry("p012", 842084432),
                    EnumEntry("p016", 909193296),
                    EnumEntry("axbxgxrx106106106106", 808534593),
                    EnumEntry("nv15", 892425806),
                    EnumEntry("q410", 808531025),
                    EnumEntry("q401", 825242705),
                    EnumEntry("xrgb16161616", 942953048),
                    EnumEntry("xbgr16161616", 942948952),
                    EnumEntry("argb16161616", 942953025),
                    EnumEntry("abgr16161616", 942948929),
                    EnumEntry("c1", 538980675),
                    EnumEntry("c2", 538980931),
                    EnumEntry("c4", 538981443),
                    EnumEntry("d1", 538980676),
                    EnumEntry("d2", 538980932),
                    EnumEntry("d4", 538981444),
                    EnumEntry("d8", 538982468),
                    EnumEntry("r1", 538980690),
                    EnumEntry("r2", 538980946),
                    EnumEntry("r4", 538981458),
                    EnumEntry("r10", 540029266),
                    EnumEntry("r12", 540160338),
                    EnumEntry("avuy8888", 1498764865),
                    EnumEntry("xvuy8888", 1498764888),
                    EnumEntry("p030", 808661072),
                    EnumEntry("rgb161616", 942950226),
                    EnumEntry("bgr161616", 942950210),
                    EnumEntry("r16f", 1210064978),
                    EnumEntry("gr1616f", 1210077767),
                    EnumEntry("bgr161616f", 1213351746),
                    EnumEntry("r32f", 1176510546),
                    EnumEntry("gr3232f", 1176523335),
                    EnumEntry("bgr323232f", 1179797314),
                    EnumEntry("abgr32323232f", 1178092097),
                    EnumEntry("nv20", 808605262),
                    EnumEntry("nv30", 808670798),
                    EnumEntry("s010", 808530003),
                    EnumEntry("s210", 808530515),
                    EnumEntry("s410", 808531027),
                    EnumEntry("s012", 842084435),
                    EnumEntry("s212", 842084947),
                    EnumEntry("s412", 842085459),
                    EnumEntry("s016", 909193299),
                    EnumEntry("s216", 909193811),
                    EnumEntry("s416", 909194323),
                    EnumEntry("xvuy2101010", 808671576),
                    EnumEntry("p230", 808661584),
                    EnumEntry("t430", 808662100),
                    EnumEntry("y8", 1497715271),
                    EnumEntry("xyyy2101010", 876695641),
                ),
            ),
        },
    ),
    "wl_buffer": Interface(
        "wl_buffer",
        1,
        requests=(Message("destroy", 0, (), is_destructor=True),),
        events=(Message("release", 0, ()),),
        enums={},
    ),
    "wl_data_offer": Interface(
        "wl_data_offer",
        4,
        requests=(
            Message(
                "accept",
                0,
                (
                    Arg("serial", "uint"),
                    Arg("mime_type", "string", allow_null=True),
                ),
            ),
            Message(
                "receive",
                1,
                (
                    Arg("mime_type", "string"),
                    Arg("fd", "fd"),
                ),
                fd_count=1,
            ),
            Message("destroy", 2, (), is_destructor=True),
            Message("finish", 3, (), since=3),
            Message(
                "set_actions",
                4,
                (
                    Arg(
                        "dnd_actions",
                        "uint",
                        enum="wl_data_device_manager.dnd_action",
                    ),
                    Arg(
                        "preferred_action",
                        "uint",
                        enum="wl_data_device_manager.dnd_action",
                    ),
                ),
                since=3,
            ),
        ),
        events=(
            Message("offer", 0, (Arg("mime_type", "string"),)),
            Message(
                "source_actions",
                1,
                (
                    Arg(
                        "source_actions",
                        "uint",
                        enum="wl_data_device_manager.dnd_action",
                    ),
                ),
                since=3,
            ),
            Message(
                "action",
                2,
                (Arg("dnd_action", "uint", enum="wl_data_device_manager.dnd_action"),),
                since=3,
            ),
        ),
        enums={
            "error": Enum(
                "error",
                (
                    EnumEntry("invalid_finish", 0),
                    EnumEntry("invalid_action_mask", 1),
                    EnumEntry("invalid_action", 2),
                    EnumEntry("invalid_offer", 3),
                ),
            ),
        },
    ),
    "wl_data_source": Interface(
        "wl_data_source",
        4,
        requests=(
            Message("offer", 0, (Arg("mime_type", "string"),)),
            Message("destroy", 1, (), is_destructor=True),
            Message(
                "set_actions",
                2,
                (Arg("dnd_actions", "uint", enum="wl_data_device_manager.dnd_action"),),
                since=3,
            ),
        ),
        events=(
            Message("target", 0, (Arg("mime_type", "string", allow_null=True),)),
            Message(
                "send",
                1,
                (
                    Arg("mime_type", "string"),
                    Arg("fd", "fd"),
                ),
                fd_count=1,
            ),
            Message("cancelled", 2, ()),
            Message("dnd_drop_performed", 3, (), since=3),
            Message("dnd_finished", 4, (), since=3),
            Message(
                "action",
                5,
                (Arg("dnd_action", "uint", enum="wl_data_device_manager.dnd_action"),),
                since=3,
            ),
        ),
        enums={
            "error": Enum(
                "error",
                (
                    EnumEntry("invalid_action_mask", 0),
                    EnumEntry("invalid_source", 1),
                ),
            ),
        },
    ),
    "wl_data_device": Interface(
        "wl_data_device",
        4,
        requests=(
            Message(
                "start_drag",
                0,
                (
                    Arg(
                        "source",
                        "object",
                        interface="wl_data_source",
                        allow_null=True,
                    ),
                    Arg("origin", "object", interface="wl_surface"),
                    Arg("icon", "object", interface="wl_surface", allow_null=True),
                    Arg("serial", "uint"),
                ),
            ),
            Message(
                "set_selection",
                1,
                (
                    Arg(
                        "source",
                        "object",
                        interface="wl_data_source",
                        allow_null=True,
                    ),
                    Arg("serial", "uint"),
                ),
            ),
            Message("release", 2, (), since=2, is_destructor=True),
        ),
        events=(
            Message("data_offer", 0, (Arg("id", "new_id", interface="wl_data_offer"),)),
            Message(
                "enter",
                1,
                (
                    Arg("serial", "uint"),
                    Arg("surface", "object", interface="wl_surface"),
                    Arg("x", "fixed"),
                    Arg("y", "fixed"),
                    Arg("id", "object", interface="wl_data_offer", allow_null=True),
                ),
            ),
            Message("leave", 2, ()),
            Message(
                "motion",
                3,
                (
                    Arg("time", "uint"),
                    Arg("x", "fixed"),
                    Arg("y", "fixed"),
                ),
            ),
            Message("drop", 4, ()),
            Message(
                "selection",
                5,
                (Arg("id", "object", interface="wl_data_offer", allow_null=True),),
            ),
        ),
        enums={
            "error": Enum(
                "error",
                (
                    EnumEntry("role", 0),
                    EnumEntry("used_source", 1),
                ),
            ),
        },
    ),
    "wl_data_device_manager": Interface(
        "wl_data_device_manager",
        4,
        requests=(
            Message(
                "create_data_source",
                0,
                (Arg("id", "new_id", interface="wl_data_source"),),
            ),
            Message(
                "get_data_device",
                1,
                (
                    Arg("id", "new_id", interface="wl_data_device"),
                    Arg("seat", "object", interface="wl_seat"),
                ),
            ),
            Message("release", 2, (), since=4, is_destructor=True),
        ),
        events=(),
        enums={
            "dnd_action": Enum(
                "dnd_action",
                (
                    EnumEntry("none", 0),
                    EnumEntry("copy", 1),
                    EnumEntry("move", 2),
                    EnumEntry("ask", 4),
                ),
                bitfield=True,
                since=3,
            ),
        },
    ),
    "wl_shell": Interface(
        "wl_shell",
        1,
        requests=(
            Message(
                "get_shell_surface",
                0,
                (
                    Arg("id", "new_id", interface="wl_shell_surface"),
                    Arg("surface", "object", interface="wl_surface"),
                ),
            ),
        ),
        events=(),
        enums={
            "error": Enum("error", (EnumEntry("role", 0),)),
        },
    ),
    "wl_shell_surface": Interface(
        "wl_shell_surface",
        1,
        requests=(
            Message("pong", 0, (Arg("serial", "uint"),)),
            Message(
                "move",
                1,
                (
                    Arg("seat", "object", interface="wl_seat"),
                    Arg("serial", "uint"),
                ),
            ),
            Message(
                "resize",
                2,
                (
                    Arg("seat", "object", interface="wl_seat"),
                    Arg("serial", "uint"),
                    Arg("edges", "uint", enum="resize"),
                ),
            ),
            Message("set_toplevel", 3, ()),
            Message(
                "set_transient",
                4,
                (
                    Arg("parent", "object", interface="wl_surface"),
                    Arg("x", "int"),
                    Arg("y", "int"),
                    Arg("flags", "uint", enum="transient"),
                ),
            ),
            Message(
                "set_fullscreen",
                5,
                (
                    Arg("method", "uint", enum="fullscreen_method"),
                    Arg("framerate", "uint"),
                    Arg("output", "object", interface="wl_output", allow_null=True),
                ),
            ),
            Message(
                "set_popup",
                6,
                (
                    Arg("seat", "object", interface="wl_seat"),
                    Arg("serial", "uint"),
                    Arg("parent", "object", interface="wl_surface"),
                    Arg("x", "int"),
                    Arg("y", "int"),
                    Arg("flags", "uint", enum="transient"),
                ),
            ),
            Message(
                "set_maximized",
                7,
                (Arg("output", "object", interface="wl_output", allow_null=True),),
            ),
            Message("set_title", 8, (Arg("title", "string"),)),
            Message("set_class", 9, (Arg("class_", "string"),)),
        ),
        events=(
            Message("ping", 0, (Arg("serial", "uint"),)),
            Message(
                "configure",
                1,
                (
                    Arg("edges", "uint", enum="resize"),
                    Arg("width", "int"),
                    Arg("height", "int"),
                ),
            ),
            Message("popup_done", 2, ()),
        ),
        enums={
            "resize": Enum(
                "resize",
                (
                    EnumEntry("none", 0),
                    EnumEntry("top", 1),
                    EnumEntry("bottom", 2),
                    EnumEntry("left", 4),
                    EnumEntry("top_left", 5),
                    EnumEntry("bottom_left", 6),
                    EnumEntry("right", 8),
                    EnumEntry("top_right", 9),
                    EnumEntry("bottom_right", 10),
                ),
                bitfield=True,
            ),
            "transient": Enum("transient", (EnumEntry("inactive", 1),), bitfield=True),
            "fullscreen_method": Enum(
                "fullscreen_method",
                (
                    EnumEntry("default", 0),
                    EnumEntry("scale", 1),
                    EnumEntry("driver", 2),
                    EnumEntry("fill", 3),
                ),
            ),
        },
    ),
    "wl_surface": Interface(
        "wl_surface",
        7,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message(
                "attach",
                1,
                (
                    Arg("buffer", "object", interface="wl_buffer", allow_null=True),
                    Arg("x", "int"),
                    Arg("y", "int"),
                ),
            ),
            Message(
                "damage",
                2,
                (
                    Arg("x", "int"),
                    Arg("y", "int"),
                    Arg("width", "int"),
                    Arg("height", "int"),
                ),
            ),
            Message("frame", 3, (Arg("callback", "new_id", interface="wl_callback"),)),
            Message(
                "set_opaque_region",
                4,
                (Arg("region", "object", interface="wl_region", allow_null=True),),
            ),
            Message(
                "set_input_region",
                5,
                (Arg("region", "object", interface="wl_region", allow_null=True),),
            ),
            Message("commit", 6, ()),
            Message(
                "set_buffer_transform",
                7,
                (Arg("transform", "int", enum="wl_output.transform"),),
                since=2,
            ),
            Message("set_buffer_scale", 8, (Arg("scale", "int"),), since=3),
            Message(
                "damage_buffer",
                9,
                (
                    Arg("x", "int"),
                    Arg("y", "int"),
                    Arg("width", "int"),
                    Arg("height", "int"),
                ),
                since=4,
            ),
            Message(
                "offset",
                10,
                (
                    Arg("x", "int"),
                    Arg("y", "int"),
                ),
                since=5,
            ),
            Message(
                "get_release",
                11,
                (Arg("callback", "new_id", interface="wl_callback"),),
                since=7,
            ),
        ),
        events=(
            Message("enter", 0, (Arg("output", "object", interface="wl_output"),)),
            Message("leave", 1, (Arg("output", "object", interface="wl_output"),)),
            Message("preferred_buffer_scale", 2, (Arg("factor", "int"),), since=6),
            Message(
                "preferred_buffer_transform",
                3,
                (Arg("transform", "uint", enum="wl_output.transform"),),
                since=6,
            ),
        ),
        enums={
            "error": Enum(
                "error",
                (
                    EnumEntry("invalid_scale", 0),
                    EnumEntry("invalid_transform", 1),
                    EnumEntry("invalid_size", 2),
                    EnumEntry("invalid_offset", 3),
                    EnumEntry("defunct_role_object", 4),
                    EnumEntry("no_buffer", 5),
                ),
            ),
        },
    ),
    "wl_seat": Interface(
        "wl_seat",
        11,
        requests=(
            Message("get_pointer", 0, (Arg("id", "new_id", interface="wl_pointer"),)),
            Message("get_keyboard", 1, (Arg("id", "new_id", interface="wl_keyboard"),)),
            Message("get_touch", 2, (Arg("id", "new_id", interface="wl_touch"),)),
            Message("release", 3, (), since=5, is_destructor=True),
        ),
        events=(
            Message(
                "capabilities",
                0,
                (Arg("capabilities", "uint", enum="capability"),),
            ),
            Message("name", 1, (Arg("name", "string"),), since=2),
        ),
        enums={
            "capability": Enum(
                "capability",
                (
                    EnumEntry("pointer", 1),
                    EnumEntry("keyboard", 2),
                    EnumEntry("touch", 4),
                ),
                bitfield=True,
            ),
            "error": Enum("error", (EnumEntry("missing_capability", 0),)),
        },
    ),
    "wl_pointer": Interface(
        "wl_pointer",
        11,
        requests=(
            Message(
                "set_cursor",
                0,
                (
                    Arg("serial", "uint"),
                    Arg("surface", "object", interface="wl_surface", allow_null=True),
                    Arg("hotspot_x", "int"),
                    Arg("hotspot_y", "int"),
                ),
            ),
            Message("release", 1, (), since=3, is_destructor=True),
        ),
        events=(
            Message(
                "enter",
                0,
                (
                    Arg("serial", "uint"),
                    Arg("surface", "object", interface="wl_surface"),
                    Arg("surface_x", "fixed"),
                    Arg("surface_y", "fixed"),
                ),
            ),
            Message(
                "leave",
                1,
                (
                    Arg("serial", "uint"),
                    Arg("surface", "object", interface="wl_surface"),
                ),
            ),
            Message(
                "motion",
                2,
                (
                    Arg("time", "uint"),
                    Arg("surface_x", "fixed"),
                    Arg("surface_y", "fixed"),
                ),
            ),
            Message(
                "button",
                3,
                (
                    Arg("serial", "uint"),
                    Arg("time", "uint"),
                    Arg("button", "uint"),
                    Arg("state", "uint", enum="button_state"),
                ),
            ),
            Message(
                "axis",
                4,
                (
                    Arg("time", "uint"),
                    Arg("axis", "uint", enum="axis"),
                    Arg("value", "fixed"),
                ),
            ),
            Message("frame", 5, (), since=5),
            Message(
                "axis_source",
                6,
                (Arg("axis_source", "uint", enum="axis_source"),),
                since=5,
            ),
            Message(
                "axis_stop",
                7,
                (
                    Arg("time", "uint"),
                    Arg("axis", "uint", enum="axis"),
                ),
                since=5,
            ),
            Message(
                "axis_discrete",
                8,
                (
                    Arg("axis", "uint", enum="axis"),
                    Arg("discrete", "int"),
                ),
                since=5,
            ),
            Message(
                "axis_value120",
                9,
                (
                    Arg("axis", "uint", enum="axis"),
                    Arg("value120", "int"),
                ),
                since=8,
            ),
            Message(
                "axis_relative_direction",
                10,
                (
                    Arg("axis", "uint", enum="axis"),
                    Arg("direction", "uint", enum="axis_relative_direction"),
                ),
                since=9,
            ),
            Message(
                "warp",
                11,
                (
                    Arg("surface_x", "fixed"),
                    Arg("surface_y", "fixed"),
                ),
                since=11,
            ),
        ),
        enums={
            "error": Enum("error", (EnumEntry("role", 0),)),
            "button_state": Enum(
                "button_state",
                (
                    EnumEntry("released", 0),
                    EnumEntry("pressed", 1),
                ),
            ),
            "axis": Enum(
                "axis",
                (
                    EnumEntry("vertical_scroll", 0),
                    EnumEntry("horizontal_scroll", 1),
                ),
            ),
            "axis_source": Enum(
                "axis_source",
                (
                    EnumEntry("wheel", 0),
                    EnumEntry("finger", 1),
                    EnumEntry("continuous", 2),
                    EnumEntry("wheel_tilt", 3, since=6),
                ),
            ),
            "axis_relative_direction": Enum(
                "axis_relative_direction",
                (
                    EnumEntry("identical", 0),
                    EnumEntry("inverted", 1),
                ),
            ),
        },
    ),
    "wl_keyboard": Interface(
        "wl_keyboard",
        11,
        requests=(Message("release", 0, (), since=3, is_destructor=True),),
        events=(
            Message(
                "keymap",
                0,
                (
                    Arg("format", "uint", enum="keymap_format"),
                    Arg("fd", "fd"),
                    Arg("size", "uint"),
                ),
                fd_count=1,
            ),
            Message(
                "enter",
                1,
                (
                    Arg("serial", "uint"),
                    Arg("surface", "object", interface="wl_surface"),
                    Arg("keys", "array"),
                ),
            ),
            Message(
                "leave",
                2,
                (
                    Arg("serial", "uint"),
                    Arg("surface", "object", interface="wl_surface"),
                ),
            ),
            Message(
                "key",
                3,
                (
                    Arg("serial", "uint"),
                    Arg("time", "uint"),
                    Arg("key", "uint"),
                    Arg("state", "uint", enum="key_state"),
                ),
            ),
            Message(
                "modifiers",
                4,
                (
                    Arg("serial", "uint"),
                    Arg("mods_depressed", "uint"),
                    Arg("mods_latched", "uint"),
                    Arg("mods_locked", "uint"),
                    Arg("group", "uint"),
                ),
            ),
            Message(
                "repeat_info",
                5,
                (
                    Arg("rate", "int"),
                    Arg("delay", "int"),
                ),
                since=4,
            ),
        ),
        enums={
            "keymap_format": Enum(
                "keymap_format",
                (
                    EnumEntry("no_keymap", 0),
                    EnumEntry("xkb_v1", 1),
                ),
            ),
            "key_state": Enum(
                "key_state",
                (
                    EnumEntry("released", 0),
                    EnumEntry("pressed", 1),
                    EnumEntry("repeated", 2, since=10),
                ),
            ),
        },
    ),
    "wl_touch": Interface(
        "wl_touch",
        11,
        requests=(Message("release", 0, (), since=3, is_destructor=True),),
        events=(
            Message(
                "down",
                0,
                (
                    Arg("serial", "uint"),
                    Arg("time", "uint"),
                    Arg("surface", "object", interface="wl_surface"),
                    Arg("id", "int"),
                    Arg("x", "fixed"),
                    Arg("y", "fixed"),
                ),
            ),
            Message(
                "up",
                1,
                (
                    Arg("serial", "uint"),
                    Arg("time", "uint"),
                    Arg("id", "int"),
                ),
            ),
            Message(
                "motion",
                2,
                (
                    Arg("time", "uint"),
                    Arg("id", "int"),
                    Arg("x", "fixed"),
                    Arg("y", "fixed"),
                ),
            ),
            Message("frame", 3, ()),
            Message("cancel", 4, ()),
            Message(
                "shape",
                5,
                (
                    Arg("id", "int"),
                    Arg("major", "fixed"),
                    Arg("minor", "fixed"),
                ),
                since=6,
            ),
            Message(
                "orientation",
                6,
                (
                    Arg("id", "int"),
                    Arg("orientation", "fixed"),
                ),
                since=6,
            ),
        ),
        enums={},
    ),
    "wl_output": Interface(
        "wl_output",
        4,
        requests=(Message("release", 0, (), since=3, is_destructor=True),),
        events=(
            Message(
                "geometry",
                0,
                (
                    Arg("x", "int"),
                    Arg("y", "int"),
                    Arg("physical_width", "int"),
                    Arg("physical_height", "int"),
                    Arg("subpixel", "int", enum="subpixel"),
                    Arg("make", "string"),
                    Arg("model", "string"),
                    Arg("transform", "int", enum="transform"),
                ),
            ),
            Message(
                "mode",
                1,
                (
                    Arg("flags", "uint", enum="mode"),
                    Arg("width", "int"),
                    Arg("height", "int"),
                    Arg("refresh", "int"),
                ),
            ),
            Message("done", 2, (), since=2),
            Message("scale", 3, (Arg("factor", "int"),), since=2),
            Message("name", 4, (Arg("name", "string"),), since=4),
            Message("description", 5, (Arg("description", "string"),), since=4),
        ),
        enums={
            "subpixel": Enum(
                "subpixel",
                (
                    EnumEntry("unknown", 0),
                    EnumEntry("none", 1),
                    EnumEntry("horizontal_rgb", 2),
                    EnumEntry("horizontal_bgr", 3),
                    EnumEntry("vertical_rgb", 4),
                    EnumEntry("vertical_bgr", 5),
                ),
            ),
            "transform": Enum(
                "transform",
                (
                    EnumEntry("normal", 0),
                    EnumEntry("90", 1),
                    EnumEntry("180", 2),
                    EnumEntry("270", 3),
                    EnumEntry("flipped", 4),
                    EnumEntry("flipped_90", 5),
                    EnumEntry("flipped_180", 6),
                    EnumEntry("flipped_270", 7),
                ),
            ),
            "mode": Enum(
                "mode",
                (
                    EnumEntry("current", 1),
                    EnumEntry("preferred", 2),
                ),
                bitfield=True,
            ),
        },
    ),
    "wl_region": Interface(
        "wl_region",
        7,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message(
                "add",
                1,
                (
                    Arg("x", "int"),
                    Arg("y", "int"),
                    Arg("width", "int"),
                    Arg("height", "int"),
                ),
            ),
            Message(
                "subtract",
                2,
                (
                    Arg("x", "int"),
                    Arg("y", "int"),
                    Arg("width", "int"),
                    Arg("height", "int"),
                ),
            ),
        ),
        events=(),
        enums={},
    ),
    "wl_subcompositor": Interface(
        "wl_subcompositor",
        1,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message(
                "get_subsurface",
                1,
                (
                    Arg("id", "new_id", interface="wl_subsurface"),
                    Arg("surface", "object", interface="wl_surface"),
                    Arg("parent", "object", interface="wl_surface"),
                ),
            ),
        ),
        events=(),
        enums={
            "error": Enum(
                "error",
                (
                    EnumEntry("bad_surface", 0),
                    EnumEntry("bad_parent", 1),
                ),
            ),
        },
    ),
    "wl_subsurface": Interface(
        "wl_subsurface",
        1,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message(
                "set_position",
                1,
                (
                    Arg("x", "int"),
                    Arg("y", "int"),
                ),
            ),
            Message(
                "place_above",
                2,
                (Arg("sibling", "object", interface="wl_surface"),),
            ),
            Message(
                "place_below",
                3,
                (Arg("sibling", "object", interface="wl_surface"),),
            ),
            Message("set_sync", 4, ()),
            Message("set_desync", 5, ()),
        ),
        events=(),
        enums={
            "error": Enum("error", (EnumEntry("bad_surface", 0),)),
        },
    ),
    "wl_fixes": Interface(
        "wl_fixes",
        2,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message(
                "destroy_registry",
                1,
                (Arg("registry", "object", interface="wl_registry"),),
            ),
            Message(
                "ack_global_remove",
                2,
                (
                    Arg("registry", "object", interface="wl_registry"),
                    Arg("name", "uint"),
                ),
                since=2,
            ),
        ),
        events=(),
        enums={
            "error": Enum("error", (EnumEntry("invalid_ack_remove", 0),)),
        },
    ),
    "zxdg_decoration_manager_v1": Interface(
        "zxdg_decoration_manager_v1",
        2,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message(
                "get_toplevel_decoration",
                1,
                (
                    Arg("id", "new_id", interface="zxdg_toplevel_decoration_v1"),
                    Arg("toplevel", "object", interface="xdg_toplevel"),
                ),
            ),
        ),
        events=(),
        enums={},
    ),
    "zxdg_toplevel_decoration_v1": Interface(
        "zxdg_toplevel_decoration_v1",
        2,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message("set_mode", 1, (Arg("mode", "uint", enum="mode"),)),
            Message("unset_mode", 2, ()),
        ),
        events=(Message("configure", 0, (Arg("mode", "uint", enum="mode"),)),),
        enums={
            "error": Enum(
                "error",
                (
                    EnumEntry("unconfigured_buffer", 0),
                    EnumEntry("already_constructed", 1),
                    EnumEntry("orphaned", 2),
                    EnumEntry("invalid_mode", 3),
                ),
            ),
            "mode": Enum(
                "mode",
                (
                    EnumEntry("client_side", 1),
                    EnumEntry("server_side", 2),
                ),
            ),
        },
    ),
    "xdg_wm_base": Interface(
        "xdg_wm_base",
        7,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message(
                "create_positioner",
                1,
                (Arg("id", "new_id", interface="xdg_positioner"),),
            ),
            Message(
                "get_xdg_surface",
                2,
                (
                    Arg("id", "new_id", interface="xdg_surface"),
                    Arg("surface", "object", interface="wl_surface"),
                ),
            ),
            Message("pong", 3, (Arg("serial", "uint"),)),
        ),
        events=(Message("ping", 0, (Arg("serial", "uint"),)),),
        enums={
            "error": Enum(
                "error",
                (
                    EnumEntry("role", 0),
                    EnumEntry("defunct_surfaces", 1),
                    EnumEntry("not_the_topmost_popup", 2),
                    EnumEntry("invalid_popup_parent", 3),
                    EnumEntry("invalid_surface_state", 4),
                    EnumEntry("invalid_positioner", 5),
                    EnumEntry("unresponsive", 6),
                ),
            ),
        },
    ),
    "xdg_positioner": Interface(
        "xdg_positioner",
        7,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message(
                "set_size",
                1,
                (
                    Arg("width", "int"),
                    Arg("height", "int"),
                ),
            ),
            Message(
                "set_anchor_rect",
                2,
                (
                    Arg("x", "int"),
                    Arg("y", "int"),
                    Arg("width", "int"),
                    Arg("height", "int"),
                ),
            ),
            Message("set_anchor", 3, (Arg("anchor", "uint", enum="anchor"),)),
            Message("set_gravity", 4, (Arg("gravity", "uint", enum="gravity"),)),
            Message(
                "set_constraint_adjustment",
                5,
                (Arg("constraint_adjustment", "uint", enum="constraint_adjustment"),),
            ),
            Message(
                "set_offset",
                6,
                (
                    Arg("x", "int"),
                    Arg("y", "int"),
                ),
            ),
            Message("set_reactive", 7, (), since=3),
            Message(
                "set_parent_size",
                8,
                (
                    Arg("parent_width", "int"),
                    Arg("parent_height", "int"),
                ),
                since=3,
            ),
            Message("set_parent_configure", 9, (Arg("serial", "uint"),), since=3),
        ),
        events=(),
        enums={
            "error": Enum("error", (EnumEntry("invalid_input", 0),)),
            "anchor": Enum(
                "anchor",
                (
                    EnumEntry("none", 0),
                    EnumEntry("top", 1),
                    EnumEntry("bottom", 2),
                    EnumEntry("left", 3),
                    EnumEntry("right", 4),
                    EnumEntry("top_left", 5),
                    EnumEntry("bottom_left", 6),
                    EnumEntry("top_right", 7),
                    EnumEntry("bottom_right", 8),
                ),
            ),
            "gravity": Enum(
                "gravity",
                (
                    EnumEntry("none", 0),
                    EnumEntry("top", 1),
                    EnumEntry("bottom", 2),
                    EnumEntry("left", 3),
                    EnumEntry("right", 4),
                    EnumEntry("top_left", 5),
                    EnumEntry("bottom_left", 6),
                    EnumEntry("top_right", 7),
                    EnumEntry("bottom_right", 8),
                ),
            ),
            "constraint_adjustment": Enum(
                "constraint_adjustment",
                (
                    EnumEntry("none", 0),
                    EnumEntry("slide_x", 1),
                    EnumEntry("slide_y", 2),
                    EnumEntry("flip_x", 4),
                    EnumEntry("flip_y", 8),
                    EnumEntry("resize_x", 16),
                    EnumEntry("resize_y", 32),
                ),
                bitfield=True,
            ),
        },
    ),
    "xdg_surface": Interface(
        "xdg_surface",
        7,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message(
                "get_toplevel",
                1,
                (Arg("id", "new_id", interface="xdg_toplevel"),),
            ),
            Message(
                "get_popup",
                2,
                (
                    Arg("id", "new_id", interface="xdg_popup"),
                    Arg("parent", "object", interface="xdg_surface", allow_null=True),
                    Arg("positioner", "object", interface="xdg_positioner"),
                ),
            ),
            Message(
                "set_window_geometry",
                3,
                (
                    Arg("x", "int"),
                    Arg("y", "int"),
                    Arg("width", "int"),
                    Arg("height", "int"),
                ),
            ),
            Message("ack_configure", 4, (Arg("serial", "uint"),)),
        ),
        events=(Message("configure", 0, (Arg("serial", "uint"),)),),
        enums={
            "error": Enum(
                "error",
                (
                    EnumEntry("not_constructed", 1),
                    EnumEntry("already_constructed", 2),
                    EnumEntry("unconfigured_buffer", 3),
                    EnumEntry("invalid_serial", 4),
                    EnumEntry("invalid_size", 5),
                    EnumEntry("defunct_role_object", 6),
                ),
            ),
        },
    ),
    "xdg_toplevel": Interface(
        "xdg_toplevel",
        7,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message(
                "set_parent",
                1,
                (Arg("parent", "object", interface="xdg_toplevel", allow_null=True),),
            ),
            Message("set_title", 2, (Arg("title", "string"),)),
            Message("set_app_id", 3, (Arg("app_id", "string"),)),
            Message(
                "show_window_menu",
                4,
                (
                    Arg("seat", "object", interface="wl_seat"),
                    Arg("serial", "uint"),
                    Arg("x", "int"),
                    Arg("y", "int"),
                ),
            ),
            Message(
                "move",
                5,
                (
                    Arg("seat", "object", interface="wl_seat"),
                    Arg("serial", "uint"),
                ),
            ),
            Message(
                "resize",
                6,
                (
                    Arg("seat", "object", interface="wl_seat"),
                    Arg("serial", "uint"),
                    Arg("edges", "uint", enum="resize_edge"),
                ),
            ),
            Message(
                "set_max_size",
                7,
                (
                    Arg("width", "int"),
                    Arg("height", "int"),
                ),
            ),
            Message(
                "set_min_size",
                8,
                (
                    Arg("width", "int"),
                    Arg("height", "int"),
                ),
            ),
            Message("set_maximized", 9, ()),
            Message("unset_maximized", 10, ()),
            Message(
                "set_fullscreen",
                11,
                (Arg("output", "object", interface="wl_output", allow_null=True),),
            ),
            Message("unset_fullscreen", 12, ()),
            Message("set_minimized", 13, ()),
        ),
        events=(
            Message(
                "configure",
                0,
                (
                    Arg("width", "int"),
                    Arg("height", "int"),
                    Arg("states", "array"),
                ),
            ),
            Message("close", 1, ()),
            Message(
                "configure_bounds",
                2,
                (
                    Arg("width", "int"),
                    Arg("height", "int"),
                ),
                since=4,
            ),
            Message("wm_capabilities", 3, (Arg("capabilities", "array"),), since=5),
        ),
        enums={
            "error": Enum(
                "error",
                (
                    EnumEntry("invalid_resize_edge", 0),
                    EnumEntry("invalid_parent", 1),
                    EnumEntry("invalid_size", 2),
                ),
            ),
            "resize_edge": Enum(
                "resize_edge",
                (
                    EnumEntry("none", 0),
                    EnumEntry("top", 1),
                    EnumEntry("bottom", 2),
                    EnumEntry("left", 4),
                    EnumEntry("top_left", 5),
                    EnumEntry("bottom_left", 6),
                    EnumEntry("right", 8),
                    EnumEntry("top_right", 9),
                    EnumEntry("bottom_right", 10),
                ),
            ),
            "state": Enum(
                "state",
                (
                    EnumEntry("maximized", 1),
                    EnumEntry("fullscreen", 2),
                    EnumEntry("resizing", 3),
                    EnumEntry("activated", 4),
                    EnumEntry("tiled_left", 5, since=2),
                    EnumEntry("tiled_right", 6, since=2),
                    EnumEntry("tiled_top", 7, since=2),
                    EnumEntry("tiled_bottom", 8, since=2),
                    EnumEntry("suspended", 9, since=6),
                    EnumEntry("constrained_left", 10, since=7),
                    EnumEntry("constrained_right", 11, since=7),
                    EnumEntry("constrained_top", 12, since=7),
                    EnumEntry("constrained_bottom", 13, since=7),
                ),
            ),
            "wm_capabilities": Enum(
                "wm_capabilities",
                (
                    EnumEntry("window_menu", 1),
                    EnumEntry("maximize", 2),
                    EnumEntry("fullscreen", 3),
                    EnumEntry("minimize", 4),
                ),
                since=5,
            ),
        },
    ),
    "xdg_popup": Interface(
        "xdg_popup",
        7,
        requests=(
            Message("destroy", 0, (), is_destructor=True),
            Message(
                "grab",
                1,
                (
                    Arg("seat", "object", interface="wl_seat"),
                    Arg("serial", "uint"),
                ),
            ),
            Message(
                "reposition",
                2,
                (
                    Arg("positioner", "object", interface="xdg_positioner"),
                    Arg("token", "uint"),
                ),
                since=3,
            ),
        ),
        events=(
            Message(
                "configure",
                0,
                (
                    Arg("x", "int"),
                    Arg("y", "int"),
                    Arg("width", "int"),
                    Arg("height", "int"),
                ),
            ),
            Message("popup_done", 1, ()),
            Message("repositioned", 2, (Arg("token", "uint"),), since=3),
        ),
        enums={
            "error": Enum("error", (EnumEntry("invalid_grab", 0),)),
        },
    ),
}
