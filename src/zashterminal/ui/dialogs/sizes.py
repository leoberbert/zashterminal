"""Sizes that do not grow with the main window.

- SSH-key windows (key tools, configuration passphrase): one shared width.
- Command Manager and its editor: a fixed size (they used 70% x 75% of the
  main window, i.e. 1342x808 on a full-screen 1920x1080 window).

All are capped at 90% of the main window. Other windows keep their own sizes.
"""

COMMAND_WINDOW_WIDTH = 760   # Command Manager and its editor: fixed, not a fraction of the window
COMMAND_WINDOW_HEIGHT = 640
KEY_WINDOW_WIDTH = 640
KEY_WINDOW_HEIGHT = 560
_PARENT_FRACTION = 0.9


def fit(parent=None, width: int = KEY_WINDOW_WIDTH, height: int = KEY_WINDOW_HEIGHT):
    """``(width, height)`` limited to 90% of the parent window, if it has a size."""
    try:
        parent_width, parent_height = parent.get_width(), parent.get_height()
    except AttributeError:
        return width, height
    if parent_width > 1:
        width = min(width, int(parent_width * _PARENT_FRACTION))
    if parent_height > 1:
        height = min(height, int(parent_height * _PARENT_FRACTION))
    return width, height
