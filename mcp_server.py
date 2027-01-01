"""Backward-compatible repo-root MCP server shim delegating to `tennenanchor.mcp_server`."""

from tennenanchor.mcp_server import main

if __name__ == "__main__":
    main()
