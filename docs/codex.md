# Configurar no Codex

Antes de começar, [instale o servidor e prepare o OAuth](installation.md). Este guia usa o Codex executado localmente, com a CLI ou extensão e acesso à venv na sua máquina.

1. Abra o arquivo `~/.codex/config.toml` do seu usuário. Se ele ainda não existir, crie-o.
2. Copie a seção de [codex.config.example.toml](../examples/codex.config.example.toml) para o arquivo. Substitua os caminhos absolutos do executável Python e do `.env`. Em macOS/Linux, o executável normalmente está em `.venv/bin/python`.
3. Abra uma nova sessão local. Na CLI, use `codex mcp list` para confirmar a entrada e `/mcp` para ver os servidores na sessão.
4. Peça ao Codex para chamar `health_check` no `zendesk-mcp` e apresentar somente o status e a versão. Use `search_tickets` com `limit=5` para confirmar a primeira leitura de chamados.

Se as variáveis já forem injetadas no processo do Codex, mantenha a lista `env_vars` para encaminhá-las e use `["-m", "zendesk_mcp", "--no-env-file"]` como argumentos. O exemplo com `.env` também aceita o encaminhamento. Nesse caso, variáveis presentes no processo têm precedência sobre o arquivo.

Se o servidor não aparecer, confirme o caminho absoluto, a instalação na venv e o contexto local da sessão. Veja [diagnóstico](troubleshooting.md) e o [guia oficial do Codex](https://learn.chatgpt.com/docs/extend/mcp?surface=cli).
