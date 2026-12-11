# Configurar no Kiro Crew

[Instale o servidor e obtenha as credenciais OAuth](installation.md) antes de começar. Este guia usa o gateway do Kiro Crew no mesmo computador em que a venv está instalada.

1. Em **Settings → Secrets**, crie `ZENDESK_CLIENT_ID` e `ZENDESK_CLIENT_SECRET` no Secrets Vault.
2. Abra **Customize → MCP Servers** e adicione um servidor local com o bloco do [exemplo do Kiro Crew](../examples/kiro-crew.mcp.example.json). Se usar o arquivo de configuração, mescle a entrada em `~/.kiro/crew/mcp.json`, dentro de `mcpServers`.
3. Ajuste o caminho absoluto do executável Python e `ZENDESK_SUBDOMAIN`. Mantenha as referências `secret://` e o argumento `--no-env-file`. Em macOS/Linux, o executável da venv normalmente termina em `.venv/bin/python`.
4. Habilite o roteamento da entrada pelo gateway. Em algumas versões, a opção aparece como **Enable MCP sharing**. Se aparecer um pedido de aprovação, confira o executável e os argumentos. Reinicie o Crew para aplicar a mudança.
5. Abra uma sessão nova no Kiro Agent. Peça para chamar `health_check` no `zendesk-mcp`. Confira sucesso, HTTP 200 e a versão. Depois, busque cinco chamados com `search_tickets` e `{"query":"status:open","limit":5}`.

O gateway resolve `secret://NOME` ao iniciar o subprocesso. A opção `--no-env-file` faz o servidor usar apenas as variáveis recebidas do gateway. Em um Crew remoto, instale o MCP no host do gateway e use os caminhos desse host. [Secrets Vault e roteamento no Kiro Crew](https://github.com/kirodotdev/KiroCrew/blob/main/docs/guides/secrets-env.md#route-the-server-through-the-gateway)

## Se aparecer `not probed`

O painel pulou a sondagem direta porque a entrada contém referências ao vault. Confirme o roteamento da entrada pelo nome correto, reinicie o Crew e use `health_check` em uma nova sessão do agente para verificar a conexão. Se a ferramenta não aparecer, confira também o modo de registro MCP do Crew, que pode impedir o gateway de iniciar servidores personalizados. [Guia de diagnóstico](troubleshooting.md)

## Kiro IDE

Na IDE, abra o arquivo MCP global `~/.kiro/settings/mcp.json` ou o do workspace `.kiro/settings/mcp.json`. Mescle a entrada do [exemplo da IDE](../examples/kiro-ide.mcp.example.json), ajuste os caminhos absolutos e aponte para um `.env` local. O exemplo da IDE funciona com o arquivo local. O exemplo com `secret://` depende do gateway do Crew. [Configuração MCP do Kiro](https://kiro.dev/docs/mcp/configuration/)
