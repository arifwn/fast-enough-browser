"""Running JavaScript (``docs/modules/js.md``, ADRs 0040 to 0042).

``js.api`` is the engine-agnostic interface, ``js.python`` the pure Python
reference engine and ``js.node`` the Node-compatible runtime. Importing this
package never imports ``js.node`` or a native engine.
"""
