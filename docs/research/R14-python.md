# R14 · Python toolchain

Reviewed 2026-12-30.

The Python release listing puts 3.14 in bugfix support and lists 3.14.11 for December 2026. The project pins CPython 3.14.11 for the application and tests. The official Windows embedded package passed SHA-256 verification and ran the local tests. Standard-library-only domain tests need no Python dependencies. [Python lifecycle](https://devguide.python.org/versions/) · [Python 3.14.11 release and checksums](https://www.python.org/downloads/release/python-31411/)

The LangGraph and MCP experiments use a separate, hash-checked dependency set. The lock was resolved with verified uv 0.13.15, binary-only installs, and a 2026-12-16 release cutoff. Its Windows-specific packages require normal site package initialization. [uv lock syntax](https://docs.astral.sh/uv/pip/compile/)
