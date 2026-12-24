# Wayland protocol XML files

These protocol specifications are used by `tools/wayland_scanner.py` to generate
`src/fastenough/ui/wayland/_protocol.py`.

Sources:
- `wayland.xml`: copied from `/usr/share/wayland/wayland.xml`.
- `xdg-shell.xml` (`stable/xdg-shell/xdg-shell.xml`),
  `viewporter.xml` (`stable/viewporter/viewporter.xml`),
  `fractional-scale-v1.xml` (`staging/fractional-scale/fractional-scale-v1.xml`),
  `cursor-shape-v1.xml` (`staging/cursor-shape/cursor-shape-v1.xml`),
  `xdg-decoration-unstable-v1.xml` (`unstable/xdg-decoration/xdg-decoration-unstable-v1.xml`),
  and `COPYING`: copied from `https://gitlab.freedesktop.org/wayland/wayland-protocols`
  at release tag `1.50`.

All files are licensed under the MIT Expat License (see `COPYING` and the
`<copyright>` block in each XML file).
