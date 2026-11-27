# MCP server

Shelfmark serves a [Model Context Protocol](https://modelcontextprotocol.io) endpoint at
`/mcp`, so an assistant such as Claude Code can search for books and start downloads.

## Turn it on

Set a long random token and restart Shelfmark:

```yaml
environment:
  SHELFMARK_MCP_TOKEN: "a-long-random-secret"
```

Every request must send `Authorization: Bearer <token>`. A request without the token, or
with a different one, gets `401`. When the variable is unset, `/mcp` answers `404`.

MCP requests act as the **first admin user**, the same identity `SHELFMARK_API_KEY` uses.
Downloads are attributed to that user and use that user's format preferences.

## Tools

| Tool | Arguments | Result |
| --- | --- | --- |
| `search` | `query`, `content_type` (`ebook` or `audiobook`, default `audiobook`) | Up to 10 books with `id`, `title`, `author` and `year`. |
| `quick_get` | `id` from `search`, `content_type` | Queues the best release, as the **Get** button does, and reports it. |

`quick_get` searches every enabled release source and picks the release itself:
preferred format first (**Preferred Book Formats** / **Preferred Audiobook Formats**),
then seed ratio, then seeders. It never asks which indexer or release to use. When no
release qualifies, the tool returns an error instead.

## Connect Claude Code

```bash
claude mcp add --scope user --transport http shelfmark https://shelfmark.example.com/mcp \
  --header "Authorization: Bearer ${SHELFMARK_MCP_TOKEN}"
```

## Transport details

The endpoint uses the Streamable HTTP transport in stateless mode. Each POST carries one
JSON-RPC message and gets one `application/json` response. Shelfmark does not open SSE
streams, so `GET /mcp` answers `405`. It does not issue session IDs.
