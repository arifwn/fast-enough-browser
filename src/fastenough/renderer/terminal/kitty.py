"""kitty graphics protocol encoder (step 1d).

Planned: transmit-and-display escape sequences with zlib-compressed RGBA,
chunked base64 payloads, image ids for reuse, and placement in cells.
Supported by kitty, Ghostty, WezTerm and Konsole.
"""
