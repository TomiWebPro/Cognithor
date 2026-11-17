# Cognithor

Backend API server and CLI for managing and routing requests to multiple LLM providers (OpenAI, Anthropic, OpenRouter, Ollama, and custom endpoints). Provides a unified gateway with encrypted payloads, JWT authentication, and optional SQLCipher-encrypted databases.

This project is an independent re-implementation of the concepts from the original [Cognithor project](https://github.com/Alex8791-cyber/cognithor), built from a different architecture. No code/implementations were cloned from the original project.

## License

This project is licensed under the **MIT-0 License with Geographic Use Restriction Addendum v1.0 (MIT + GURAv1)**.

The MIT-0 base license grants standard permissions, including the rights to use, copy, modify, merge, publish, distribute, sublicense, and sell the software. However, the GURAv1 addendum revokes these permissions for any individual or entity residing in, incorporated in, or operating within:

- **Brazil**
- States of **California**, **Texas**, **Utah**, **Louisiana**, **Colorado**, **Illinois**, **New York** (USA)

See the [LICENSE](./LICENSE) file for full terms. The original Cognithor project is fully open source.

## Apps

| Icon | App ID | Name | Version | Description |
| --- | --- | --- | --- | --- |
| ✏️ | `edit_file` | Edit File | 1.0.0 | Edit a text file by replacing an exact string match with new text. Useful for targeted changes without rewriting the whole file. |
| 🌐 | `fetch_url` | Fetch URL | 1.0.0 | Fetch content from public HTTP/HTTPS URLs with capped size/timeout. Destination safety policy: blocks localhost/loopback, private, link-local, multicast, reserved, and unspecified targets (including DNS results and redirects) by default; optional _app_config.allowed_hosts can explicitly allow specific hosts. |
| 🔍 | `file_search` | File Search | 1.0.0 | Search the local filesystem for files and directories whose name matches a pattern (glob like '*.py' or plain substring). Returns matching paths with size and type metadata. |
| 👁️ | `file_watch` | File Watch | 1.0.0 | Snapshot a file or directory and detect changes (added, removed, modified) by comparing against a previous snapshot. Pass back the returned snapshot as 'previous_snapshot' on subsequent executes to see what changed. |
| 📁 | `list_directory` | List Directory | 1.0.0 | List the contents of a directory on the local filesystem. Returns file and folder names with metadata such as size. |
| 📄 | `read_from_file` | Read From File | 1.1.0 | Read a bounded window of a file from the local filesystem. Returns capped text content with size/line metadata and truncation info. Use offset/max_chars to page through large files across turns. |
| 🗄️ | `sqlite_query` | SQLite Query | 1.0.0 | Run SQL queries against a local SQLite database file. Supports SELECT and write statements; returns rows/columns for result sets and changes for modifications. |
| 💻 | `terminal` | Terminal | 1.0.2 | Execute allowlisted commands on the local system (safe-by-default, no shell). Allowed binaries: cat, date, echo, ls, pwd, uname, whoami. Commands are tokenized with shlex and run with shell=False; no shell metacharacters/chaining/redirection/newlines, no path-prefixed binaries or general-purpose interpreters. Guardrails: max 1024 chars/32 args, timeout capped at 60000ms, stdout/stderr truncated. |
| 🔎 | `web_search` | Web Search | 1.0.0 | Search the web for a query and return top result links, titles, and snippets. Uses DuckDuckGo Lite search (no API key required). |
| 📝 | `write_to_file` | Write To File | 1.0.0 | Write content to a file on the local filesystem. Can create new files or overwrite existing ones. |
