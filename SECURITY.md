# Security and privacy

This is a local preview, not a hardened isolation boundary. The assistant uses typed tools and checks target paths; model-generated free-form shell commands are not executed. Confirm sensitive actions and model-inferred plans; macOS permission prompts remain in force. Do not disable macOS controls. Treat browser/document content as untrusted; never approve surprising actions based on page text. Do not grant wider filesystem access than necessary.

Keep personal histories, keys and model files outside the source tree. User-triggered browser/search actions contact external sites. No network service is exposed by this release.

For vulnerability reporting, use GitHub's private vulnerability reporting if the repository owner enables it. Do not include personal history or credentials in public issues.
