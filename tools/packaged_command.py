#!/usr/bin/python3
"""Starts GCM where a .deb or an .rpm installed it: each of its commands in /usr/bin is this
file (#563). The Makefile copies it there, and puts GCM's modules in the folder named below."""

import sys

sys.path.insert(0, "/usr/share/gnome-connection-manager/python")

from gnome_connection_manager.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
