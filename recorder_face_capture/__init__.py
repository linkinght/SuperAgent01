"""Half-body portrait capture for the ZUOFU L9 bike recorder.

The recorder exposes a UVC ("PC Camera") stream.  This package watches that
stream, detects motion and faces, crops a head-and-torso portrait and files it
into an Obsidian person archive through the archive's own PowerShell tool.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
