"""Backward-compatible repo-root CLI shim delegating to `tennenanchor.cli`."""

from tennenanchor.cli import main

if __name__ == "__main__":
    main()
