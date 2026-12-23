"""Main entry point for Gnome Connection Manager."""

import sys


def run(argv: list[str] | None = None) -> int:
    """Run the Gnome Connection Manager application.

    It sets nothing in the environment: every program GCM starts, a console above all, inherits
    it. `app.py` finds its own data folder, and reads the `GCM_DATA_DIR` a user set. A GCM up to
    2.3.0 set that, `GCM_GLADE_DIR` and `GCM_SCRIPTS_DIR`, and gave them to its tabs (#636).

    Args:
        argv: Command line arguments (defaults to sys.argv)

    Returns:
        Exit code
    """
    # Read by nothing below: app.main() takes sys.argv itself (#337).
    if argv is None:  # pragma: no mutate
        argv = sys.argv  # pragma: no mutate

    # Import and run the original application
    # This maintains backward compatibility while we refactor
    from gnome_connection_manager import app

    # Call main() which creates Wmain and runs it
    app.main()
    return 0
