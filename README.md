# HyperRelay

HyperRelay is a self-hosted AI coding IDE that runs in your browser. It works
with many model providers -- Anthropic, Google, OpenAI, xAI and others -- from
one editor and one chat, and it has a phone mode so you can use the IDE from
your phone.

## About this snapshot

This is a frozen showcase snapshot, dated 2026-12-05, of a project in active
private development. It shows the app's code and its tests as they stood on
that day. It is not kept up to date, and it does not take pull requests.

## Running it

You need Python 3.10 or newer.

1. Install the dependencies:

   ```
   pip install -r requirements.txt
   ```

   On Windows, `setup.bat` or `install_dependencies.bat` does this for you.

2. Start the server:
   - Windows: run `restart_server.bat`
   - Any system: `python server.py`

3. Open http://localhost:8080 in your browser.

4. Bring your own provider keys: open Settings in the IDE and add a key for
   each provider you want to use. Keys stay on your machine. Never commit a
   key to a repository.

### Phone mode

`Start_IDE_For_Phone_EXPOSED.bat` starts the server open to your local
network, so a phone on the same wifi can reach it. Anyone on that network can
then reach the IDE too; use it only on a network you trust, and use
`restart_server.bat` when you only need this machine.

## License

HyperRelay is licensed under the GNU Affero General Public License v3.0
(AGPL-3.0). See `LICENSE`.
