#!/bin/zsh
# Double-click in Finder to open the SourceLoop widget. Keep this Terminal window open while you use it.
cd "${0:A:h}"
exec .venv/bin/python widget.py
