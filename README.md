# T32X

Use **T3 Code** and **Codex** on the same Mac with one conversation history. Open a project in the T32X environment inside T3. Send a plain text message, wait for the answer, then continue in either app.

[Setup and interactive example](https://samspring.github.io/T32X/) · [Report a bug](https://github.com/SamSpring/T32X/issues) · [Security](SECURITY.md) · [MIT license](LICENSE)

<img src="docs/menu.png" width="312" alt="T32X menu preview with synthetic project and chat counts">

**Experimental Mac source release.** The bridge relies on particular desktop builds and local data formats. An update to either app can interrupt the connection. There is no prebuilt or notarized download. T32X is independent of OpenAI and T3 Code.

## Compatibility

The reference setup uses Apple silicon, macOS 27.3, T3 Code (Beta) 0.1.18, the Codex desktop in ChatGPT 26.1218.102019, its bundled Codex CLI 0.180.0-alpha.5.1 and Python 3.14. The menu targets macOS 14 or later. Other combinations are unverified.

- Start both desktop apps once and sign in. T3 Code (Beta) and ChatGPT need to be in Applications. T3’s command-line tool must be available at `~/.t3/bin/t3`. The expected Codex executable is listed in [guard.py](t32x/guard.py).
- Use the default local Codex and T3 profiles. Check that your projects and conversations are visible in Codex. The bridge expects the local project, history and queue stores, a working desktop URL handler and two available loopback ports, 39148 and 39149.
- Building requires a current Swift toolchain with the macOS SDK, Git and Python 3.11 or later with venv and pip. The installer uses Xcode Command Line Tools and downloads the Python dependencies from your configured package index.

## Install from source

Review the [installer](install.sh), [build script](build.sh) and [security notes](SECURITY.md) first. Run these commands in Terminal.

```sh
git clone --branch v0.1.2 --depth 1 https://github.com/SamSpring/T32X.git
cd T32X
./install.sh
```

The installer builds and locally signs the menu, checks the Python environment with isolated tests and opens `~/Applications/T32X.app`. It keeps versioned bridge code and pairing state under `~/Library/Application Support/T32X`. You can close Terminal after it finishes.

1. Click the **2** with arrows in the menu bar and choose **Connect T3**. Review the access prompt and accept the local invitation in T3. A single Mac desktop is supported.
2. Open an eligible chat under **T32X** in T3 and the same project in regular Codex. Use a disposable chat with limited permissions for your first check.
3. Wait for each reply before switching. For a new chat, use an existing T32X project, a supported Codex model and a plain text first message. The first message creates one conversation in Codex. Use Codex for files, approvals and tool details.
4. **Open at Login** starts T32X and opens Codex when you sign in. T3’s launch preference stays as you set it. **Stop T32X** disconnects the bridge and leaves both desktop apps open. **Quit** also closes the menu.

**Pair only a Mac you trust.** T3 can read eligible conversations and submit text using the Codex chat’s existing access. Full access may run commands, change files and use the network without approval. Keep Codex open and check its prompts. Normal model usage and account limits apply. This release has no mobile access.

## What happens to a message

- Codex holds the original. T32X reads the local project map and current account’s interactive conversations, then supplies a list and text history to the paired desktop. T3 can cache this view.
- A send checks the pairing, chat, project, last visible history and writer. The bridge uses the native queue and asks the regular desktop to pick up accepted input. It keeps local receipts to recognize replays. It never automatically sends a test prompt.
- Existing T3 projects keep their own behavior. An old import can hide a shared row to avoid a duplicate. The bridge leaves imports and conflicting histories alone. Archive, rename and delete in the owning app. Project pins on T32X are local preferences.
- If a send or reply is uncertain, **check the original in Codex before doing anything else**. Never resend just because a view is slow. Do not delete locks, queue records or receipts. Some unsupported chats may stay unavailable.
- A **Listening** menu means the bridge is waiting for T3 to connect. Bring T3 forward and use its Retry control if necessary. The menu counts reflect the latest sidebar sent to the desktop.

## Updates and removal

Choose **Check for Updates** in the menu. T32X checks version tags on the public GitHub repository over HTTPS. Choosing **Install** builds the selected source and restarts T32X. Review the version and commit first. The update trusts this repository and your Python package index. The installer keeps the previous app and source versions. Custom external bridge installations update only the menu. Check your login preference and any macOS permission prompts after an update.

To stop using T32X, finish outstanding replies, turn off Open at Login, stop T32X and quit the menu. Remove only the T32X connection in T3. Move the app to Trash. Keep the support folder private, especially while any delivery is unconfirmed. Removing T32X does not delete Codex conversations.

## Development

Run the tests in an isolated Python environment with [requirements.txt](requirements.txt) installed.

```sh
python3 -B -m unittest discover -s tests
./build.sh "$(mktemp -d)"
```

The tests use generated IDs, temporary directories and simulated deliveries. They do not contact a model. The local bridge was checked with both desktop apps. The exported build was also tested in an isolated home with a real T3 authentication service and Codex reader, a simulated desktop client and a synthetic conversation. A fresh end-to-end test on an unrelated Mac remains outstanding.

## License

T32X is free and open source under the [MIT License](LICENSE). This license also covers the T32X source in [v0.1.1](https://github.com/SamSpring/T32X/tree/v0.1.1). Your usual Codex account limits and charges still apply.

Copyright © 2026 SamSpring.
