# Zendesk MCP

Servidor local de **somente leitura** para consultar chamados do Zendesk pelo Kiro Crew, Codex ou Claude. Expõe 13 ferramentas MCP via stdio, com paginação, respostas compactas e autenticação OAuth 2.0. Foi projetado para triagem e análise de suporte sem enviar o objeto completo de cada chamado ao agente.

## Comece aqui

1. Tenha Python 3.11 ou superior e uma conta Zendesk Support com acesso aos recursos que você quer consultar.
2. Peça ao administrador do Zendesk um cliente OAuth confidencial. Guarde o identificador e o segredo no vault ou em um arquivo local ignorado pelo Git.
3. Baixe ou clone este repositório e abra a pasta do projeto. Use o [guia de instalação e OAuth](docs/installation.md) para preparar a venv e as credenciais.
4. Configure seu cliente e abra uma nova sessão.

| Cliente local | Como configurar | Modelo |
| --- | --- | --- |
| Kiro Crew | [Secrets Vault e gateway](docs/kiro.md) | [JSON do Crew](examples/kiro-crew.mcp.example.json) |
| Codex | [CLI e extensão](docs/codex.md) | [TOML do Codex](examples/codex.config.example.toml) |
| Claude | [Desktop e Claude Code](docs/claude.md) | [JSON do Desktop](examples/claude-desktop.config.example.json) |

Na primeira sessão, peça ao cliente para chamar `health_check` no servidor `zendesk-mcp`. Confira `success: true`, `status: "ok"` e `server_version`. O teste faz uma leitura mínima de grupos e precisa ter permissão para consultá-los. Para uma primeira busca, chame `search_tickets` com:

```json
{"query":"status:open","limit":5}
```

## Como funciona

O cliente inicia um subprocesso Python via stdio. O servidor obtém um token OAuth com `client_credentials`, guarda o token temporariamente em memória e envia as requisições apenas ao subdomínio Zendesk configurado. A camada de ferramentas aplica limites de página e tamanho, informa quando há dados adicionais e expõe métricas de duração e tentativas.

`scan_ticket_patterns` consolida grandes janelas de tickets usando Search Export. O MCP devolve agrupamentos, possíveis incidentes, IDs de evidência e métricas de cobertura. Um token permite continuar a coleta ou consultar candidatos adicionais. [Contrato da ferramenta](docs/tools.md#scan_ticket_patterns) · [SPEC do Detection Engine](docs/spec-detection-v0.3.0.md)

- **Busca e triagem.** Listagens retornam resumos por padrão. Use `page_token` para continuar ou `search_mode: "export"` para consultas extensas por cursor.
- **Detalhes sob demanda.** Consulte comentários, auditorias, conversas paralelas e campos personalizados conforme as permissões da conta.
- **Contexto controlado.** Use `fields` ou `field_path` para recuperar partes de um chamado. Status, contagem de requisições e tamanho da resposta ajudam a diagnosticar o uso.
- **Segurança.** A instalação local mantém as credenciais fora dos exemplos. Configure o cliente de IA de acordo com a política da sua organização, pois os registros devolvidos podem chegar ao agente e ao seu provedor.

## Documentação

- [Instalação, OAuth e variáveis de ambiente](docs/installation.md)
- [Ferramentas, parâmetros e exemplos](docs/tools.md)
- [Endpoints e permissões Zendesk](docs/api-reference.md)
- [Diagnóstico](docs/troubleshooting.md) e [segurança](SECURITY.md)
- [Histórico de mudanças](CHANGELOG.md) e [roadmap](ROADMAP.md)

## Desenvolvimento

No Windows, depois de criar a venv:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m pytest -m "not integration"
.\.venv\Scripts\python.exe scripts/benchmark_payload.py
```

A suíte padrão usa dados fictícios. O benchmark mede o volume da API simulada e do JSON devolvido ao cliente. O [guia de instalação](docs/installation.md) descreve o teste opcional em uma conta autorizada.

Projeto independente, sem afiliação com Zendesk, Kiro, OpenAI ou Anthropic.
