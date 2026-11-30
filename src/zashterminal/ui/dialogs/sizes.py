"""One size for the application's windows, so none opens huge.

Every dialog or tool window uses ``STANDARD_WIDTH`` x ``STANDARD_HEIGHT``,
never larger than the main window it belongs to (``fit``). Saved sizes from
older versions are capped (``cap_saved``). Compact prompts (a few fields)
keep their own small size.
"""

STANDARD_WIDTH = 720
STANDARD_HEIGHT = 600
PREFERENCES_WIDTH = 960   # sidebar + page + live preview need more room
PREFERENCES_HEIGHT = 680
_PARENT_FRACTION = 0.9


def fit(parent=None, width: int = STANDARD_WIDTH, height: int = STANDARD_HEIGHT):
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


def cap_saved(width, height):
    """Cap a size saved by an older version to the standard window size."""
    return min(int(width), STANDARD_WIDTH), min(int(height), STANDARD_HEIGHT)
