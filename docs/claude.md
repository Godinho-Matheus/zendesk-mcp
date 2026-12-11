# Configurar no Claude

[Instale o servidor e configure um `.env` local](installation.md) antes de fazer a conexão. As duas opções usam um processo local via stdio.

## Claude Desktop

1. No aplicativo, abra **Settings → Developer → Edit Config**, quando disponível. No Windows, o caminho padrão é `%APPDATA%\Claude\claude_desktop_config.json`. No macOS, é `~/Library/Application Support/Claude/claude_desktop_config.json`.
2. Inclua a entrada `zendesk-mcp` de [claude-desktop.config.example.json](../examples/claude-desktop.config.example.json) dentro de `mcpServers`. Preserve os outros servidores existentes. Ajuste os caminhos absolutos de Python e do `.env`. No JSON, duplique as barras invertidas dos caminhos Windows.
3. Encerre completamente o Desktop e abra-o de novo. Na conversa, localize as ferramentas do servidor e peça a execução de `health_check`. O retorno deve incluir a versão instalada.

Essa conexão usa o processo local do Desktop. O conector remoto na interface web exige um servidor remoto e não usa este JSON. [Guia oficial do MCP para servidores locais](https://modelcontextprotocol.io/docs/develop/connect-local-servers) · [Ajuda do Claude Desktop](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)

## Claude Code

Execute no diretório do projeto que usará o servidor. A opção `--scope local` registra o servidor para o seu usuário nesse projeto. No PowerShell, ajuste o diretório de instalação:

```powershell
$zendeskDir = 'C:\Projetos\zendesk-mcp'
$zendeskPython = Join-Path $zendeskDir '.venv\Scripts\python.exe'
$zendeskEnv = Join-Path $zendeskDir '.env'
claude mcp add --transport stdio --scope local zendesk-mcp -- "$zendeskPython" -m zendesk_mcp --env-file "$zendeskEnv"
claude mcp list
```

Em macOS/Linux, substitua o comando após `--` pelo caminho absoluto de `.venv/bin/python` e indique o `.env` absoluto. Abra ou reinicie uma sessão do Claude Code nesse projeto, consulte `/mcp` e peça a execução de `health_check`. Políticas corporativas do Claude podem limitar servidores locais. [Documentação do Claude Code](https://code.claude.com/docs/en/mcp)
