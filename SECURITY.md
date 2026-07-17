# Security Policy

## Reporting

Do not publish suspected vulnerabilities, credentials, private documents, or exploit details in a public issue. Use the repository's GitHub **Security** tab to submit a private vulnerability report.

Include the affected component and version, reproduction steps using non-sensitive data, impact, and any proposed mitigation.

## Deployment boundary

- Do not publish service ports to the internet.
- Attach services only to the Docker network required by Dify.
- Generate independent random API keys and store them in `.env` or a secrets manager.
- Mount skill data read-only.
- Treat converted PDFs, Markdown, extracted images, and skill packages as potentially confidential.
- Review unsigned `.difypkg` source before changing Dify signature-verification policy.

The project does not provide authentication for public internet exposure, tenant isolation, or a substitute for workflow-level authorization.
