# MinerU PDF to Markdown Dify Plugin

Configure the Provider with the self-hosted adapter URL and its API key. The `pdf_to_markdown` tool accepts a Dify file object directly and returns:

- Markdown as the normal tool text output
- named workflow variables such as `markdown`, `filename`, and `pages`
- a downloadable `.md` blob

The plugin contains no MinerU model or runtime. Deploy `services/mineru-adapter` separately.
