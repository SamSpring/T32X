# Reporting a security issue

Use [private vulnerability reporting](https://github.com/SamSpring/T32X/security/advisories/new) to contact the maintainer. Please keep sensitive details out of public issues. Include the software versions, what you expected and a minimal example with invented data.

Never attach pairing links, access tokens, logs containing paths or message text, account directories, chat histories or database files.

## Scope

The public build binds to IPv4 loopback on one Mac. It runs a dedicated T3 host and a local Codex app server. The normal desktop handles new input. The bridge checks the T3 client process, active pairing, target, visible history and desktop writer. These checks rely on local macOS process information and the installed applications. They cannot protect against a compromised account, client or machine.

Pairing grants access across the eligible local catalogue. T3 and Codex may cache or transmit information in accordance with their own settings. Commands, file access, network use and charges are governed by your Codex session. Use limited permissions wherever possible.

The menu checks for updates only on request. It compares Git tags and checks out the selected commit over HTTPS before building. The code is locally signed for execution. Tags have no separate publisher signature. Review the source and package dependencies before installing. If a pairing or message looks wrong, stop sending, verify the original, and disconnect T32X in T3.
