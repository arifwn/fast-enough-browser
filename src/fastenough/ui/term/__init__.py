"""The terminal layer of the terminal shell, standard library only (ADR 0010).

``output`` draws frames of styled cells, ``input``, ``input_posix`` and
``input_windows`` turn what the terminal sends into events, ``capabilities``
finds out what the terminal can do and ``widgets`` holds the browser's
controls. ``python -m fastenough.ui.term.demo`` puts them together.
"""
