# Windows release candidate packaging

The local candidate is `hermes_career-0.1.0-py3-none-any.whl`, SHA-256 `23c9da5973ce4bdb8209abad4ad17472fc4a58252db6e9cb26e4da86da6b8e8d`. It is available at `.hermes/m112-wheel/` in the workspace. All 62 packaged HERMES members matched the checkout byte for byte. The version is the project's existing local candidate version. [Build transcript](m112-wheel-build.txt)

A new Windows virtual environment was created from a NuGet-distributed CPython 3.14.10 executable whose Authenticode signature validated to Python Software Foundation. The wheel and dependencies were installed into that new environment, and `pip check` passed. The installer and audit ran separately from the test environment. An earlier Python 3.12.8 compatibility check preceded the final rebuilt wheel and is outside the release profile. [Clean Windows install](m112-wheel314-install.txt) · [Exact runtime constraints](m112-python314-constraints.txt) · [Earlier compatibility check](m112-packaging.json) · [Patched Python release](https://www.python.org/downloads/release/python-31410/) · [Registry evidence](m112-python314-audit.json)

| Release check | Observation |
|---|---|
| Installed artifact | Started with the installed interpreter in isolated mode from a disposable directory. Wheel asset loading was independent of the Git checkout. |
| Bundled assets | Installed HTML referenced the delivered JavaScript. The installed bundle served 303,277 bytes and the Windows OCR script was present as package data. |
| Loopback and bootstrap | The live process's listener was `127.0.0.1:8765`. A second submission of the same one-use bootstrap token received HTTP 403. |
| Duplicate instance | A second process using the occupied port failed independently and left the original process running. |
| Graceful shutdown | Authenticated wheel shutdown returned cleanly. Chromium also opened the PowerShell-launched dashboard and used its real confirmation dialog to shut down the launcher process. |
| Forced termination | The serving process was terminated after staging a fictional record. A new process reopened the same SQLite database and found the staged record. |
| Additive setup and migration | An existing version 1 fixture database with protected fictional profile data gained the Nexus schema. Its profile and revision were retained. |
| Same-account backup and restore | SQLite backup returned integrity `ok`. The installed wheel restored the protected profile, source and preferences under the same Windows account. |
| Expired grants and unresolved attempts | A separately asserted version 1 WAL snapshot retained an expired grant and an admitted but unresolved attempt. The grant remained unusable and restart preserved admission and uncertainty. |

[Installed wheel and launcher observations](m112-packaging314.json) · [Expired grant, WAL and OCR assertions](m112-privacy-tests.txt) · [Restore fixture](../tests/test_m111_privacy.py)
