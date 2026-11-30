"""Size shared by the SSH-key windows (key tools, configuration passphrase).

Both open at the same width so they look like one family, and never larger
than 90% of the main window. Other windows keep their own sizes.
"""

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
